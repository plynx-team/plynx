"""Tests for operation progress: the SDK helper, the runner, the run state and the stream."""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from plynx.api_models import NodeStatus, RunState, RunStatus, RunStatusData
from plynx.engine import ExecutionRequest, LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.reset import apply_reset, plan_reset
from plynx.engine.runner import _MAX_PARTIAL_LINE_BYTES, _NodeLogWriter, _pump_fd1
from plynx.registry.pack_registry import PackRegistry
from plynx.server import create_app
from plynx.store import RunStore
from plynx.workflow.models import parse_workflow_yaml
from plynx_sdk import progress
from plynx_sdk.log_mux import log_mux_context
from plynx_sdk.protocol import (
    LOG_MUX_ENV,
    PROGRESS_ENV,
    PROGRESS_FILENAME,
    PROGRESS_FRAME_HEADER,
    InputsManifest,
    ScalarValue,
)

# ``plynx_sdk.progress`` is the function, so fetch the module that holds its state.
progress_module = importlib.import_module("plynx_sdk.progress")


class _Output:
    """Parsed view of everything written to the fake stdout."""

    def __init__(self, raw: io.BytesIO) -> None:
        self._raw = raw

    def _lines(self) -> list[str]:
        # Not splitlines(): it also breaks at the frame marker \x1e.
        return self._raw.getvalue().decode("utf-8").split("\n")[:-1]

    @property
    def frames(self) -> list[dict[str, Any]]:
        return [
            json.loads(line.removeprefix(PROGRESS_FRAME_HEADER))
            for line in self._lines()
            if line.startswith(PROGRESS_FRAME_HEADER)
        ]

    @property
    def log(self) -> list[str]:
        return [
            line.removeprefix("\x1ePLYNX:stdout:")
            for line in self._lines()
            if not line.startswith(PROGRESS_FRAME_HEADER)
        ]


@contextmanager
def _capture(monkeypatch: pytest.MonkeyPatch, *, supported: bool = True) -> Iterator[_Output]:
    """Run the block as a harness child whose engine does or does not support progress."""
    raw = io.BytesIO()
    monkeypatch.setenv(LOG_MUX_ENV, "1")
    if supported:
        monkeypatch.setenv(PROGRESS_ENV, "1")
    else:
        monkeypatch.delenv(PROGRESS_ENV, raising=False)
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="utf-8"))
    with log_mux_context():
        try:
            yield _Output(raw)
        finally:
            progress_module.finish_progress()


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(progress_module, "_clock", fake)
    return fake


def test_iterable_form_reports_start_and_end(monkeypatch: pytest.MonkeyPatch) -> None:
    with _capture(monkeypatch) as out:
        assert list(progress(["a", "b", "c"], desc="Reviewing videos")) == ["a", "b", "c"]

    first, last = out.frames[0], out.frames[-1]
    assert (first["desc"], first["n"], first["total"], first["unit"]) == (
        "Reviewing videos",
        0,
        3,
        "it",
    )
    assert first["postfix"] == ""
    assert last["n"] == 3
    assert last["started_at"] == first["started_at"] <= last["updated_at"]
    assert out.log == [
        "Reviewing videos: 0/3 (0%), 0s elapsed",
        "Reviewing videos: 3/3 (100%), 0s elapsed",
    ]


def test_manual_form_reports_description_and_postfix(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with (
        _capture(monkeypatch) as out,
        progress(total=28, desc="Fitting", unit="round", initial=4) as bar,
    ):
        clock.now += 1
        bar.update(2)
        clock.now += 1
        bar.set_description("Refining")
        clock.now += 1
        bar.set_postfix(loss=0.123456, step=7)

    assert [frame["n"] for frame in out.frames] == [4, 6, 6, 6]
    assert out.frames[-1]["desc"] == "Refining"
    assert out.frames[-1]["postfix"] == "loss=0.123, step=7"
    assert out.log[-1] == "Refining: 6/28 (21%), 3s elapsed, loss=0.123, step=7"


def test_unknown_total(monkeypatch: pytest.MonkeyPatch) -> None:
    with _capture(monkeypatch) as out:
        list(progress((n for n in range(5)), unit="file"))

    assert out.frames[-1]["total"] is None
    assert out.log[-1] == "Progress: 5 file, 0s elapsed"


def test_log_lines_are_at_most_every_30_seconds(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with _capture(monkeypatch) as out, progress(total=100, desc="Slow") as bar:
        for _ in range(100):
            clock.now += 1.5
            bar.update()

    # Start, one line at each full 30 seconds of the 150, and the end.
    assert out.log == [
        "Slow: 0/100 (0%), 0s elapsed",
        "Slow: 20/100 (20%), 30s elapsed",
        "Slow: 40/100 (40%), 1m elapsed",
        "Slow: 60/100 (60%), 1m elapsed",
        "Slow: 80/100 (80%), 2m elapsed",
        "Slow: 100/100 (100%), 2m elapsed",
        "Slow: 100/100 (100%), 2m elapsed",
    ]


def test_million_items_is_rate_limited_and_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    started = time.monotonic()
    with _capture(monkeypatch) as out:
        for _ in progress(range(1_000_000)):
            pass
        elapsed = time.monotonic() - started

    assert elapsed < 10.0
    # The first frame, then two per second, then the one sent when the operation ends.
    assert len(out.frames) <= 2 * elapsed + 2
    assert out.frames[-1]["n"] == 1_000_000
    assert len(out.log) == 2


def test_last_count_is_sent_while_an_item_is_slow(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    with _capture(monkeypatch) as out:
        for item in progress(range(4)):
            if item == 3:
                deadline = time.monotonic() + 5.0
                while out.frames[-1]["n"] != 3 and time.monotonic() < deadline:
                    time.sleep(0.02)
                seen.append(out.frames[-1]["n"])

    assert seen == [3]


def test_updates_from_worker_threads_are_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    with _capture(monkeypatch) as out, progress(total=8000, desc="Threads") as bar:

        def _work() -> None:
            for _ in range(1000):
                bar.update()

        workers = [threading.Thread(target=_work) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

    assert out.frames[-1]["n"] == 8000
    assert out.log[-1].startswith("Threads: 8000/8000 (100%)")


ABANDONED_LOOP = """
import gc, importlib, threading, time
from plynx_sdk import log_mux, progress

module = importlib.import_module("plynx_sdk.progress")
gc.disable()


class Cycle:
    pass


def abandon():
    cycle = Cycle()
    cycle.me, cycle.loop = cycle, iter(progress(range(3), desc="Abandoned"))
    next(cycle.loop)


with log_mux.log_mux_context():
    bar = progress(total=5, desc="Live")
    abandon()
    time.sleep(0.6)  # The next update is sent at once, by the thread below.
    sending = threading.Event()
    emit, controller, main = module.emit_mux_progress, log_mux._ACTIVE_LOG_MUX, threading.get_ident()
    write_frame = controller._write_frame_locked

    def slow_emit(payload):
        sending.set()
        time.sleep(0.3)
        return emit(payload)

    def collect_then_write(header, payload):
        if threading.get_ident() == main and payload == "text":
            gc.collect()
        write_frame(header, payload)

    module.emit_mux_progress = slow_emit
    controller._write_frame_locked = collect_then_write
    worker = threading.Thread(target=bar.update, daemon=True)
    worker.start()
    assert sending.wait(10)
    print("text")
    worker.join()
"""


def test_an_abandoned_loop_closed_during_output_does_not_block_other_threads() -> None:
    done = subprocess.run(
        [sys.executable, "-c", ABANDONED_LOOP],
        env=os.environ | {LOG_MUX_ENV: "1", PROGRESS_ENV: "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert "\x1ePLYNX:stdout:text\n" in done.stdout


def test_only_the_outermost_bar_is_reported(monkeypatch: pytest.MonkeyPatch, clock: _Clock) -> None:
    with _capture(monkeypatch) as out:
        for _ in progress(range(3), desc="Outer"):
            for _ in progress(range(50), desc="Inner"):
                clock.now += 1

    assert {frame["desc"] for frame in out.frames} == {"Outer"}
    assert all(line.startswith("Outer: ") for line in out.log)
    assert out.frames[-1]["n"] == 3


def test_bars_in_sequence_replace_each_other(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with _capture(monkeypatch) as out:
        for desc in ("First", "Second"):
            clock.now += 1
            list(progress(range(2), desc=desc))

    assert out.frames[-1]["desc"] == "Second"
    assert out.frames[-1]["n"] == 2
    assert [line.split(",")[0] for line in out.log] == [
        "First: 0/2 (0%)",
        "First: 2/2 (100%)",
        "Second: 0/2 (0%)",
        "Second: 2/2 (100%)",
    ]


def test_a_finished_bar_that_was_not_closed_does_not_block(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with _capture(monkeypatch) as out:
        done = progress(total=2, desc="Done")
        done.update(2)
        clock.now += 1
        list(progress(range(3), desc="Next"))

    assert out.frames[-1]["desc"] == "Next"
    assert out.frames[-1]["n"] == 3
    # The first bar still gets its end line when the operation ends.
    assert out.log[-1].startswith("Done: 2/2 (100%)")


def test_a_dropped_bar_that_was_not_closed_does_not_block(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with _capture(monkeypatch) as out:

        def _half() -> None:
            bar = progress(total=10, desc="Half")
            clock.now += 1
            bar.update(5)

        _half()
        clock.now += 1
        list(progress(range(3), desc="Next"))

    assert out.frames[-1]["desc"] == "Next"
    assert any(line.startswith("Half: 5/10 (50%), ") for line in out.log[1:])


def test_exception_keeps_the_count_and_the_error(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    with _capture(monkeypatch) as out:
        with pytest.raises(KeyError, match="boom"):
            for item in progress(range(10), desc="Loop"):
                clock.now += 1
                if item == 4:
                    raise KeyError("boom")
        with pytest.raises(KeyError, match="boom"), progress(total=10, desc="Block") as bar:
            clock.now += 1
            bar.update(3)
            raise KeyError("boom")

    assert [f["n"] for f in out.frames if f["desc"] == "Loop"][-1] == 4
    assert out.frames[-1]["n"] == 3


def test_update_after_close_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    with _capture(monkeypatch) as out:
        bar = progress(total=5)
        bar.update(2)
        bar.close()
        bar.close()
        bar.update(3)

    assert out.frames[-1]["n"] == 2
    assert len(out.log) == 2


def test_engine_without_support_gets_only_log_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    with _capture(monkeypatch, supported=False) as out:
        list(progress(range(3), desc="Plain"))

    assert out.frames == []
    assert out.log == ["Plain: 0/3 (0%), 0s elapsed", "Plain: 3/3 (100%), 0s elapsed"]


def test_outside_plynx_writes_only_log_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(LOG_MUX_ENV, raising=False)
    # A process started by an operation inherits the flag but has no log framing.
    monkeypatch.setenv(PROGRESS_ENV, "1")
    list(progress(range(2), desc="Local"))
    progress_module.finish_progress()

    assert capsys.readouterr().out == (
        "Local: 0/2 (0%), 0s elapsed\nLocal: 2/2 (100%), 0s elapsed\n"
    )


def test_long_text_and_numbers_from_libraries_stay_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Count:
        """Stands in for a NumPy scalar, which ``json`` cannot encode."""

        def __init__(self, value: float) -> None:
            self.value = value

        def __float__(self) -> float:
            return float(self.value)

        def __radd__(self, other: float) -> Count:
            return Count(other + self.value)

    with (
        _capture(monkeypatch) as out,
        progress(total=float("inf"), desc="d\nesc " + "x" * 10_000) as bar,
    ):
        bar.update(Count(3))  # type: ignore[arg-type]
        bar.set_postfix(note="y" * 10_000)

    last = out.frames[-1]
    assert last["n"] == 3
    assert last["total"] is None
    assert len(last["desc"]) <= 200 and "\n" not in last["desc"]
    assert len(last["postfix"]) <= 200


def test_a_count_that_is_not_a_number_keeps_the_error(monkeypatch: pytest.MonkeyPatch) -> None:
    with (
        _capture(monkeypatch),
        pytest.raises(KeyError, match="boom"),
        progress(total=10) as bar,
    ):
        bar.update(float("nan"))
        raise KeyError("boom")


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


def _frame(**overrides: Any) -> bytes:
    payload = {
        "desc": "Reviewing",
        "n": 3,
        "total": 10,
        "unit": "it",
        "postfix": "",
        "started_at": 100.0,
        "updated_at": 101.0,
    } | overrides
    return f"{PROGRESS_FRAME_HEADER}{json.dumps(payload)}\n".encode()


def _pump(tmp_path: Path, chunks: list[bytes]) -> tuple[Path, str, str]:
    """Feed ``chunks`` to the runner as separate pipe reads."""
    progress_path = tmp_path / PROGRESS_FILENAME
    stdout_path = tmp_path / "stdout.log"
    combined_path = tmp_path / "combined.jsonl"
    writer = _NodeLogWriter(
        stdout_path,
        tmp_path / "stderr.log",
        combined_path,
        start_seq=0,
        progress_path=progress_path,
    )

    class _Reader:
        def __init__(self) -> None:
            self._chunks = list(chunks)

        async def read(self, size: int) -> bytes:
            if not self._chunks:
                return b""
            chunk, rest = self._chunks[0][:size], self._chunks[0][size:]
            self._chunks[:1] = [rest] if rest else []
            return chunk

    asyncio.run(_pump_fd1(_Reader(), writer))  # type: ignore[arg-type]
    writer.close()
    return (
        progress_path,
        stdout_path.read_text(encoding="utf-8"),
        combined_path.read_text(encoding="utf-8"),
    )


@pytest.mark.parametrize("split", [1, 7, 12, 16, 17, 40])
def test_runner_reads_a_frame_split_between_two_chunks(tmp_path: Path, split: int) -> None:
    frame = _frame()
    path, stdout, combined = _pump(tmp_path, [frame[:split], frame[split:]])

    assert json.loads(path.read_text(encoding="utf-8"))["n"] == 3
    assert stdout == ""
    assert combined == ""


@pytest.mark.parametrize("before_cut", [0, 1, 8, 15, 16, 30, 100])
def test_runner_keeps_a_frame_across_the_partial_line_limit(
    tmp_path: Path, before_cut: int
) -> None:
    """A long line without a newline is cut; the cut must not split the frame after it."""
    raw = b"A" * (_MAX_PARTIAL_LINE_BYTES - before_cut)
    frame = _frame()
    # The frame's newline arrives in a later read, after the buffer is over the limit.
    path, stdout, combined = _pump(tmp_path, [raw + frame[:-1], frame[-1:]])

    assert json.loads(path.read_text(encoding="utf-8"))["n"] == 3
    assert stdout.count("A") == len(raw)
    assert "PLYNX" not in stdout and "Reviewing" not in stdout
    assert "Reviewing" not in combined


def test_runner_ignores_an_invalid_frame(tmp_path: Path) -> None:
    chunks = [
        _frame(n=5),
        f"{PROGRESS_FRAME_HEADER}not json\n".encode(),
        _frame(n="7"),
        _frame(extra=1),
        _frame(total=float("nan")),
        f"{PROGRESS_FRAME_HEADER}[1]\n".encode(),
        b"after\n",
    ]
    path, stdout, _combined = _pump(tmp_path, chunks)

    assert json.loads(path.read_text(encoding="utf-8"))["n"] == 5
    assert stdout == "after\n"


PROGRESS_OPS = """from __future__ import annotations

import os
import time
from typing import TypedDict

from plynx_sdk import Op, progress


class CountOp(Op):
    TITLE = "Count with progress"

    class Outputs(TypedDict):
        total: int

    def run(self, items: int = 5, fail_at: int = -1, wait_at: int = -1) -> Outputs:
        print("flag=" + os.environ.get("PLYNX_PROGRESS", "unset"))
        total = 0
        for item in progress(range(items), desc="Counting"):
            if item == fail_at:
                raise RuntimeError(f"item {item} failed")
            if item == wait_at:
                time.sleep(60)
            total += 1
        return {"total": total}


class QuietOp(Op):
    TITLE = "No progress"

    class Outputs(TypedDict):
        total: int

    def run(self, items: int = 5) -> Outputs:
        return {"total": items}
"""


def _write_pack(workspace: Path) -> None:
    pack = workspace / "custom_packs" / "progress_pack"
    source = pack / "src" / "progress_pack"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("", encoding="utf-8")
    (source / "ops.py").write_text(PROGRESS_OPS, encoding="utf-8")
    (pack / "pyproject.toml").write_text(
        '[project]\nname = "progress-pack"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write_pack(tmp_path)
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda _: True)
    return tmp_path


def _request(node_dir: Path, op: str, **inputs: int) -> ExecutionRequest:
    return ExecutionRequest(
        run_id="r_progress",
        node_id="count",
        op=f"progress_pack/ops:{op}",
        attempt=1,
        node_dir=node_dir,
        inputs=InputsManifest(
            inputs={name: ScalarValue(value=value) for name, value in inputs.items()}
        ),
    )


def _node_dir(workspace: Path) -> Path:
    return workspace / ".plynx" / "runs" / "r_progress" / "nodes" / "count"


def _logs(workspace: Path, stream: str) -> str:
    path = workspace / ".plynx" / "runs" / "r_progress" / "logs" / f"count.{stream}"
    return path.read_text(encoding="utf-8")


def test_executor_writes_the_latest_state(workspace: Path) -> None:
    node_dir = _node_dir(workspace)
    result = asyncio.run(LocalExecutor(workspace).run(_request(node_dir, "CountOp", items=50)))

    assert result.status == NodeStatus.SUCCESS, result.error
    saved = json.loads((node_dir / PROGRESS_FILENAME).read_text(encoding="utf-8"))
    assert (saved["desc"], saved["n"], saved["total"]) == ("Counting", 50, 50)
    assert _logs(workspace, "stdout.log").splitlines() == [
        "flag=1",
        "Counting: 0/50 (0%), 0s elapsed",
        "Counting: 50/50 (100%), 0s elapsed",
    ]
    assert _logs(workspace, "stderr.log") == ""
    assert "updated_at" not in _logs(workspace, "combined.jsonl")


def test_executor_keeps_the_bar_of_a_failed_attempt_and_drops_it_on_retry(
    workspace: Path,
) -> None:
    node_dir = _node_dir(workspace)
    executor = LocalExecutor(workspace)
    failed = asyncio.run(executor.run(_request(node_dir, "CountOp", items=10, fail_at=4)))

    assert failed.status == NodeStatus.FAILED
    assert failed.error == "RuntimeError: item 4 failed"
    assert json.loads((node_dir / PROGRESS_FILENAME).read_text(encoding="utf-8"))["n"] == 4

    retried = asyncio.run(executor.run(_request(node_dir, "QuietOp")))

    assert retried.status == NodeStatus.SUCCESS, retried.error
    assert not (node_dir / PROGRESS_FILENAME).exists()
    assert sorted(path.name for path in node_dir.iterdir()) == [
        "inputs.json",
        "outputs.json",
        "workdir",
    ]


def test_executor_keeps_the_bar_after_a_cancel(workspace: Path) -> None:
    node_dir = _node_dir(workspace)
    saved = node_dir / PROGRESS_FILENAME

    async def _run() -> NodeStatus:
        cancel = asyncio.Event()
        request = replace(_request(node_dir, "CountOp", items=10, wait_at=3), cancel_event=cancel)
        task = asyncio.create_task(LocalExecutor(workspace).run(request))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if saved.is_file() and json.loads(saved.read_text(encoding="utf-8"))["n"] == 3:
                break
            await asyncio.sleep(0.05)
        cancel.set()
        return (await task).status

    assert asyncio.run(_run()) == NodeStatus.CANCELED
    assert json.loads(saved.read_text(encoding="utf-8"))["n"] == 3


def test_scratch_run_does_not_claim_progress_support(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(PROGRESS_ENV, "1")
    node_dir = _node_dir(workspace)
    node_dir.mkdir(parents=True)
    (node_dir / "inputs.json").write_text(InputsManifest().to_json(), encoding="utf-8")
    output: list[str] = []

    code = asyncio.run(
        LocalExecutor(workspace).run_in_scratch(
            node_dir,
            "progress_pack/ops:CountOp",
            on_stdout=output.append,
            on_stderr=output.append,
        )
    )

    assert code == 0, output
    assert "flag=unset" in "".join(output)
    assert "PLYNX:" not in "".join(output)


def test_new_attempt_drops_the_bar_before_the_executor_runs(workspace: Path) -> None:
    """A retry that fails before it starts must not show the previous attempt's bar."""
    (workspace / "workflows").mkdir()
    content = (
        b"version: 1\nname: count\nnodes:\n  count:\n"
        b"    op: progress_pack/ops:CountOp\n    inputs:\n      fail_at: 2\n"
    )
    (workspace / "workflows" / "count.yaml").write_bytes(content)
    store = RunStore(workspace)
    scheduler = Scheduler(store, LocalExecutor(workspace), PackRegistry(workspace))
    state = asyncio.run(
        scheduler.run(
            parse_workflow_yaml(content),
            workflow_path="workflows/count.yaml",
            workflow_bytes=content,
        )
    )
    saved = scheduler.store.run_dir(state.id) / "nodes" / "count" / PROGRESS_FILENAME
    assert state.status == RunStatus.FAILED
    assert saved.is_file()

    def _fail_inputs(*args: object, **kwargs: object) -> object:
        raise ValueError("inputs are gone")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scheduler, "_build_inputs_manifest", _fail_inputs)
        state = asyncio.run(scheduler.resume(state.id, options=SchedulerOptions()))

    assert state.nodes["count"].error == "inputs are gone"
    assert not saved.exists()


def _scheduled_run(workspace: Path, inputs: str) -> tuple[Scheduler, RunState]:
    content = (
        "version: 1\nname: count\nnodes:\n  count:\n"
        f"    op: progress_pack/ops:CountOp\n    inputs: {{{inputs}}}\n"
    ).encode()
    (workspace / "workflows").mkdir(exist_ok=True)
    (workspace / "workflows" / "count.yaml").write_bytes(content)
    scheduler = Scheduler(RunStore(workspace), LocalExecutor(workspace), PackRegistry(workspace))
    state = asyncio.run(
        scheduler.run(
            parse_workflow_yaml(content),
            workflow_path="workflows/count.yaml",
            workflow_bytes=content,
        )
    )
    return scheduler, state


def test_duplicate_keeps_the_bar_and_reset_archives_it(workspace: Path) -> None:
    scheduler, state = _scheduled_run(workspace, "fail_at: 2")
    store = scheduler.store
    assert state.status == RunStatus.FAILED

    child = store.duplicate_run(state.id)
    node_dir = store.run_dir(child) / "nodes" / "count"
    assert json.loads((node_dir / PROGRESS_FILENAME).read_text(encoding="utf-8"))["n"] == 2

    registry = PackRegistry(workspace)
    plan = plan_reset(store, registry, child, ["count"])
    apply_reset(store, registry, child, ["count"], plan.plan_id)

    assert not (node_dir / PROGRESS_FILENAME).exists()
    assert len(list(node_dir.glob(f"attempts/*/{PROGRESS_FILENAME}"))) == 1


def test_progress_is_not_part_of_the_cache_or_the_result(workspace: Path) -> None:
    scheduler, first = _scheduled_run(workspace, "items: 4")
    node_dir = scheduler.store.run_dir(first.id) / "nodes" / "count"
    assert (node_dir / PROGRESS_FILENAME).is_file()
    assert "Counting" not in (node_dir / "result.json").read_text(encoding="utf-8")

    scheduler, second = _scheduled_run(workspace, "items: 4")
    node_dir = scheduler.store.run_dir(second.id) / "nodes" / "count"

    assert second.nodes["count"].cache_hit
    assert second.nodes["count"].cache_key == first.nodes["count"].cache_key
    assert not (node_dir / PROGRESS_FILENAME).exists()


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


def _saved_progress(**overrides: Any) -> str:
    return _frame(**overrides).decode("utf-8").removeprefix(PROGRESS_FRAME_HEADER)


def _sse(body: str) -> list[tuple[str, int | None, dict[str, Any]]]:
    frames = []
    for block in body.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "data" in fields:
            seq = int(fields["id"]) if "id" in fields else None
            frames.append((fields["event"], seq, json.loads(fields["data"])))
    return frames


def _running_run(workspace: Path) -> tuple[RunStore, str, Path]:
    store = RunStore(workspace)
    run_id = store.create_run(
        workflow_path="workflows/test.yaml",
        workflow_bytes=b"version: 1\nname: test\nnodes: {}\n",
        node_ids=["count", "quiet"],
        status=RunStatus.RUNNING,
    )
    return store, run_id, store.node_dir(run_id, "count") / PROGRESS_FILENAME


def test_run_state_from_the_server_has_progress(tmp_path: Path) -> None:
    store, run_id, path = _running_run(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_saved_progress(n=7), encoding="utf-8")
    app = create_app(tmp_path)

    async def _get() -> RunState:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(f"/api/v1/runs/{run_id}")
            return RunState.model_validate(response.json())

    state = asyncio.run(_get())
    assert state.nodes["count"].progress is not None
    assert state.nodes["count"].progress.n == 7
    assert state.nodes["quiet"].progress is None
    stored = store.get_run_state(run_id)
    assert stored is not None and stored.nodes["count"].progress is None

    path.write_text("{broken", encoding="utf-8")
    assert asyncio.run(_get()).nodes["count"].progress is None


def test_stream_sends_node_progress_without_storing_it(tmp_path: Path) -> None:
    store, run_id, path = _running_run(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_saved_progress(n=1), encoding="utf-8")
    event_log = store.event_log(run_id)
    event_log.append("run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING))
    app = create_app(tmp_path)

    async def _stream() -> str:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def _advance() -> None:
                await asyncio.sleep(0.4)
                path.write_text(_saved_progress(n=2), encoding="utf-8")
                await asyncio.sleep(0.4)
                # The last state is written as the run ends.
                path.write_text(_saved_progress(n=10), encoding="utf-8")
                store.update_run_status(run_id, RunStatus.SUCCESS)
                event_log.append(
                    "run_status", RunStatusData(run_id=run_id, status=RunStatus.SUCCESS)
                )

            task = asyncio.create_task(_advance())
            response = await client.get(f"/api/v1/runs/{run_id}/stream", timeout=20.0)
            await task
            return response.text

    frames = _sse(asyncio.run(_stream()))
    updates = [(seq, data) for event, seq, data in frames if event == "node_progress"]
    assert [data["data"]["progress"]["n"] for _, data in updates] == [1, 2, 10]
    assert all(seq is None for seq, _ in updates)
    assert updates[0][1]["data"]["run_id"] == run_id
    assert updates[0][1]["data"]["node_id"] == "count"
    assert [seq for event, seq, _ in frames if event == "run_status"] == [1, 2]
    assert "node_progress" not in (store.run_dir(run_id) / "events.jsonl").read_text(
        encoding="utf-8"
    )
