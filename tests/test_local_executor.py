"""Tests for Task 1.5: ``LocalExecutor.run``, environment build, logs, and exit-code mapping."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

from plynx.api_models import NodeStatus
from plynx.engine import (
    ExecutionRequest,
    Executor,
    LocalExecutor,
    create_executor,
)
from plynx_sdk.protocol import InputsManifest, ScalarValue

EXIT_TEST_OPS_CODE = '''"""Ops exercising every row of the PROTOCOL.md exit-code table."""

from __future__ import annotations

import os
import sys
import time
from typing import TypedDict

from plynx_sdk import Op


class LoudSuccessOp(Op):
    """Prints to stdout and stderr and returns a valid output."""

    TITLE = "Loud success"

    class Outputs(TypedDict):
        out: str

    def run(self, msg: str = "hi") -> Outputs:
        print(f"stdout:{msg}", flush=True)
        print(f"stderr:{msg}", file=sys.stderr, flush=True)
        return {"out": msg.upper()}


class RaiseErrorOp(Op):
    """Raises ValueError -> exit 1."""

    TITLE = "Raise error"

    class Outputs(TypedDict):
        out: str

    def run(self) -> Outputs:
        raise ValueError("op exploded")


class BadOutputProtocolOp(Op):
    """Returns invalid output keys -> harness exits 2."""

    TITLE = "Bad output"

    class Outputs(TypedDict):
        out: str

    def run(self) -> Outputs:
        return {"wrong": "key"}  # type: ignore[typeddict-item]


class RawExitOp(Op):
    """Calls os._exit(code) directly to simulate arbitrary exit codes or missing manifests."""

    TITLE = "Raw exit"

    class Outputs(TypedDict):
        out: str

    def run(self, code: int = 3) -> Outputs:
        os._exit(code)


class SleepOp(Op):
    """Sleeps so timeout and cancel can be tested."""

    TITLE = "Sleep op"

    class Outputs(TypedDict):
        out: str

    def run(self, seconds: float = 30.0) -> Outputs:
        time.sleep(seconds)
        return {"out": "done"}
'''


def _add_exit_test_module_to_standard_io() -> Path:
    """Create a temporary or fixture pack in tmp_path or return standard_io path."""
    return Path(__file__).resolve().parent.parent / "builtin_packs" / "standard_io"


def _create_fixture_pack(base_dir: Path) -> Path:
    """Create a standalone fixture pack that reuses standard_io's pyproject.toml."""
    std_io = _add_exit_test_module_to_standard_io()
    pack_dir = base_dir / "custom_packs" / "exit_pack"
    src_dir = pack_dir / "src" / "exit_pack"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(EXIT_TEST_OPS_CODE, encoding="utf-8")

    # Point plynx-sdk to the repo's packages/plynx-sdk path
    sdk_dir = (std_io.parent.parent / "packages" / "plynx-sdk").as_posix()
    pyproject = f"""[project]
name = "exit-pack"
version = "2.0.0"
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[tool.uv.sources]
plynx-sdk = {{ path = "{sdk_dir}", editable = true }}

[build-system]
requires = ["uv_build>=0.9.0,<0.10"]
build-backend = "uv_build"

[tool.uv.build-backend]
module-name = "exit_pack"
"""
    (pack_dir / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return pack_dir


def test_executor_factory_returns_local_executor(tmp_path: Path) -> None:
    """create_executor() returns LocalExecutor and satisfies Executor protocol."""
    executor = create_executor(tmp_path)
    assert isinstance(executor, LocalExecutor)
    assert isinstance(executor, Executor)


def test_local_executor_runs_standard_io_directly_without_uv_env(
    tmp_path: Path,
) -> None:
    """Built-in stdlib-only standard_io runs directly via sys.executable without uv sync."""
    executor = LocalExecutor(tmp_path)
    statuses_first: list[NodeStatus] = []
    node_dir_1 = tmp_path / ".plynx" / "runs" / "r1" / "nodes" / "echo"

    req_1 = ExecutionRequest(
        run_id="r1",
        node_id="echo",
        op="standard_io/demo:Echo",
        attempt=1,
        node_dir=node_dir_1,
        inputs=InputsManifest(inputs={"text": ScalarValue(value="hello direct")}),
        on_status=statuses_first.append,
    )
    res_1 = asyncio.run(executor.run(req_1))
    assert res_1.status == NodeStatus.SUCCESS, res_1.error
    assert res_1.exit_code == 0
    assert res_1.outputs is not None
    assert res_1.outputs.outputs == {"text": ScalarValue(value="hello direct")}
    assert statuses_first == [NodeStatus.RUNNING]

    envs_dir = tmp_path / ".plynx" / "envs"
    assert not envs_dir.exists()

    # Checkpoints also work under direct execution
    statuses_second: list[NodeStatus] = []
    node_dir_2 = tmp_path / ".plynx" / "runs" / "r1" / "nodes" / "pick"
    req_2 = ExecutionRequest(
        run_id="r1",
        node_id="pick",
        op="standard_io/interactive:AskChoice",
        attempt=1,
        node_dir=node_dir_2,
        inputs=InputsManifest(
            inputs={
                "question": ScalarValue(value="foo or woo?"),
                "options_csv": ScalarValue(value="foo, woo"),
            }
        ),
        on_status=statuses_second.append,
    )
    res_2 = asyncio.run(executor.run(req_2))
    assert res_2.status == NodeStatus.WAITING_FOR_USER
    assert res_2.exit_code == 10
    assert res_2.checkpoint is not None
    assert res_2.checkpoint.checkpoint_id == "cp_0"
    assert statuses_second == [NodeStatus.RUNNING]


def test_local_executor_custom_pack_emits_building_environment_once(
    tmp_path: Path,
) -> None:
    """Custom pack first run emits BUILDING_ENVIRONMENT -> RUNNING; second run skips it."""
    pack_dir = _create_fixture_pack(tmp_path)
    uv_bin = shutil.which("uv")
    assert uv_bin is not None
    subprocess.run([uv_bin, "lock", "--project", str(pack_dir)], cwd=pack_dir, check=True)
    executor = LocalExecutor(tmp_path)
    statuses_first: list[NodeStatus] = []
    node_dir_1 = tmp_path / ".plynx" / "runs" / "r1" / "nodes" / "loud1"

    req_1 = ExecutionRequest(
        run_id="r1",
        node_id="loud1",
        op="exit_pack/ops:LoudSuccessOp",
        attempt=1,
        node_dir=node_dir_1,
        inputs=InputsManifest(inputs={"msg": ScalarValue(value="first")}),
        on_status=statuses_first.append,
    )
    res_1 = asyncio.run(executor.run(req_1))
    assert res_1.status == NodeStatus.SUCCESS, res_1.error
    assert statuses_first == [NodeStatus.BUILDING_ENVIRONMENT, NodeStatus.RUNNING]

    envs_dir = tmp_path / ".plynx" / "envs"
    built_envs = list(envs_dir.glob("exit_pack-*"))
    assert len(built_envs) == 1
    assert (built_envs[0] / "pyvenv.cfg").is_file()

    statuses_second: list[NodeStatus] = []
    node_dir_2 = tmp_path / ".plynx" / "runs" / "r1" / "nodes" / "loud2"
    req_2 = ExecutionRequest(
        run_id="r1",
        node_id="loud2",
        op="exit_pack/ops:LoudSuccessOp",
        attempt=1,
        node_dir=node_dir_2,
        inputs=InputsManifest(inputs={"msg": ScalarValue(value="second")}),
        on_status=statuses_second.append,
    )
    res_2 = asyncio.run(executor.run(req_2))
    assert res_2.status == NodeStatus.SUCCESS, res_2.error
    assert statuses_second == [NodeStatus.RUNNING]


def test_local_executor_exit_code_table_logs_timeout_and_cancel(tmp_path: Path) -> None:
    """Covers every row in PROTOCOL.md's exit-code table, log capture, timeout, and cancel."""
    _create_fixture_pack(tmp_path)
    executor = LocalExecutor(tmp_path)
    run_nodes_dir = tmp_path / ".plynx" / "runs" / "r_exit" / "nodes"
    logs_dir = tmp_path / ".plynx" / "runs" / "r_exit" / "logs"

    # 1. Exit 0 with valid outputs.json + stdout/stderr log capture across attempts
    loud_dir = run_nodes_dir / "loud"
    res_a1 = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="loud",
                op="exit_pack/ops:LoudSuccessOp",
                attempt=1,
                node_dir=loud_dir,
                inputs=InputsManifest(inputs={"msg": ScalarValue(value="one")}),
            )
        )
    )
    assert res_a1.status == NodeStatus.SUCCESS
    assert res_a1.outputs is not None
    assert res_a1.outputs.outputs == {"out": ScalarValue(value="ONE")}

    res_a2 = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="loud",
                op="exit_pack/ops:LoudSuccessOp",
                attempt=2,
                node_dir=loud_dir,
                inputs=InputsManifest(inputs={"msg": ScalarValue(value="two")}),
            )
        )
    )
    assert res_a2.status == NodeStatus.SUCCESS
    stdout_text = (logs_dir / "loud.stdout.log").read_text(encoding="utf-8")
    stderr_text = (logs_dir / "loud.stderr.log").read_text(encoding="utf-8")
    assert "stdout:one" in stdout_text
    assert "--- attempt 2 ---" in stdout_text
    assert "stdout:two" in stdout_text
    assert "stderr:one" in stderr_text
    assert "--- attempt 2 ---" in stderr_text
    assert "stderr:two" in stderr_text

    # 2. Exit 1 (op raised exception) -> FAILED
    res_err = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="err_node",
                op="exit_pack/ops:RaiseErrorOp",
                attempt=1,
                node_dir=run_nodes_dir / "err_node",
                inputs=InputsManifest(),
            )
        )
    )
    assert res_err.status == NodeStatus.FAILED
    assert res_err.exit_code == 1
    assert res_err.error is not None
    assert "ValueError: op exploded" in res_err.error

    # 3. Exit 2 (harness protocol error: bad output keys) -> FAILED
    res_bad_out = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="bad_out",
                op="exit_pack/ops:BadOutputProtocolOp",
                attempt=1,
                node_dir=run_nodes_dir / "bad_out",
                inputs=InputsManifest(),
            )
        )
    )
    assert res_bad_out.status == NodeStatus.FAILED
    assert res_bad_out.exit_code == 2

    # 4. Any other non-zero exit code (e.g. exit 3) -> FAILED
    res_exit3 = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="exit3",
                op="exit_pack/ops:RawExitOp",
                attempt=1,
                node_dir=run_nodes_dir / "exit3",
                inputs=InputsManifest(inputs={"code": ScalarValue(value=3)}),
            )
        )
    )
    assert res_exit3.status == NodeStatus.FAILED
    assert res_exit3.exit_code == 3

    # 5. Exit 0 without outputs.json -> FAILED (protocol error)
    res_exit0_no_manifest = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="exit0_no_out",
                op="exit_pack/ops:RawExitOp",
                attempt=1,
                node_dir=run_nodes_dir / "exit0_no_out",
                inputs=InputsManifest(inputs={"code": ScalarValue(value=0)}),
            )
        )
    )
    assert res_exit0_no_manifest.status == NodeStatus.FAILED
    assert res_exit0_no_manifest.exit_code == 0
    assert res_exit0_no_manifest.error is not None
    assert "protocol error" in res_exit0_no_manifest.error

    # 6. Exit 10 without checkpoint.json -> FAILED (protocol error)
    res_exit10_no_cp = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="exit10_no_cp",
                op="exit_pack/ops:RawExitOp",
                attempt=1,
                node_dir=run_nodes_dir / "exit10_no_cp",
                inputs=InputsManifest(inputs={"code": ScalarValue(value=10)}),
            )
        )
    )
    assert res_exit10_no_cp.status == NodeStatus.FAILED
    assert res_exit10_no_cp.exit_code == 10
    assert res_exit10_no_cp.error is not None
    assert "protocol error" in res_exit10_no_cp.error

    # 7. Engine timeout -> CANCELED
    res_timeout = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="timeout_node",
                op="exit_pack/ops:SleepOp",
                attempt=1,
                node_dir=run_nodes_dir / "timeout_node",
                inputs=InputsManifest(inputs={"seconds": ScalarValue(value=30.0)}),
                timeout=0.3,
            )
        )
    )
    assert res_timeout.status == NodeStatus.CANCELED
    assert res_timeout.error is not None
    assert "timeout" in res_timeout.error

    # 8. Engine cancel_event -> CANCELED
    async def _run_and_cancel() -> None:
        cancel_ev = asyncio.Event()

        async def _trigger_cancel() -> None:
            await asyncio.sleep(0.2)
            cancel_ev.set()

        trigger_task = asyncio.create_task(_trigger_cancel())
        res_cancel = await executor.run(
            ExecutionRequest(
                run_id="r_exit",
                node_id="cancel_node",
                op="exit_pack/ops:SleepOp",
                attempt=1,
                node_dir=run_nodes_dir / "cancel_node",
                inputs=InputsManifest(inputs={"seconds": ScalarValue(value=30.0)}),
                cancel_event=cancel_ev,
            )
        )
        await trigger_task
        assert res_cancel.status == NodeStatus.CANCELED
        assert res_cancel.error == "canceled"

    asyncio.run(_run_and_cancel())


def _create_mux_fixture_pack(base_dir: Path) -> Path:
    pack_dir = base_dir / "custom_packs" / "mux_pack"
    src_dir = pack_dir / "src" / "mux_pack"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        '''from __future__ import annotations

import os
import sys
from typing import TypedDict

from plynx_sdk import AgentOp, Op


class OrderedAgentFailureOp(AgentOp):
    """Writes stdout -> stderr -> mock agent turn -> stdout -> raises RuntimeError."""

    TITLE = "Ordered Agent Failure"
    ALLOW_EXTRA_INPUTS = False

    class Outputs(TypedDict):
        text: str

    def run(self, provider: str = "mock", model: str = "") -> Outputs:
        print("stdout 1", flush=True)
        print("stderr 1", file=sys.stderr, flush=True)
        self.run_agent(
            prompt="Run a mock turn",
            provider=provider,
            model=model,
            mock_responses={"status": "completed", "outputs": {"text": "agent-ok"}},
        )
        print("stdout 2", flush=True)
        raise RuntimeError("boom after agent turn")


class HugeAndRawFdOp(Op):
    """Writes >100 KiB lines without newlines and mid-line raw FD 1 bytes."""

    TITLE = "Huge and Raw FD"

    class Outputs(TypedDict):
        ok: bool

    def run(self) -> Outputs:
        os.write(1, b"raw-prefix")
        print("framed-after-raw", flush=True)
        sys.stdout.write("A" * 110_000)
        sys.stdout.flush()
        sys.stderr.write("E" * 110_000)
        sys.stderr.flush()
        os.write(1, b"B" * 110_000)
        return {"ok": True}
''',
        encoding="utf-8",
    )
    (pack_dir / "pyproject.toml").write_text(
        '[project]\nname = "mux-pack"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    return pack_dir


def test_local_executor_combined_log_ordering_agent_single_emission_and_rest_api(
    tmp_path: Path, monkeypatch: object
) -> None:
    """stdout -> stderr -> AgentOp mock turn -> stdout -> RuntimeError preserves exact order."""
    import json

    import httpx
    from plynx.server import create_app
    from plynx.store import RunStore

    _create_mux_fixture_pack(tmp_path)
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda _: True)  # type: ignore[attr-defined]

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/mux.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=["agent_fail"],
    )
    node_dir = store.node_dir(run_id, "agent_fail")
    logs_dir = store.run_dir(run_id) / "logs"

    executor = LocalExecutor(tmp_path)
    res = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id=run_id,
                node_id="agent_fail",
                op="mux_pack/ops:OrderedAgentFailureOp",
                attempt=1,
                node_dir=node_dir,
                inputs=InputsManifest(),
            )
        )
    )
    assert res.status == NodeStatus.FAILED
    assert res.error is not None and "RuntimeError: boom after agent turn" in res.error

    stdout_text = (logs_dir / "agent_fail.stdout.log").read_text(encoding="utf-8")
    stderr_text = (logs_dir / "agent_fail.stderr.log").read_text(encoding="utf-8")
    combined_raw = (logs_dir / "agent_fail.combined.jsonl").read_text(encoding="utf-8")

    # Zero framing bytes leak into stdout.log or stderr.log.
    assert "\x1ePLYNX:" not in stdout_text
    assert "\x1ePLYNX:" not in stderr_text
    assert "stdout 1" in stdout_text
    assert "stdout 2" in stdout_text
    # Agent turn summary is emitted once as an agent entry, never duplicated in stdout.log.
    assert "status=completed" not in stdout_text
    assert "stderr 1" in stderr_text
    assert "RuntimeError: boom after agent turn" in stderr_text

    records = [json.loads(line) for line in combined_raw.splitlines() if line.strip()]
    seqs = [r["seq"] for r in records]
    assert seqs == list(range(1, len(records) + 1))

    idx_out1 = [
        i for i, r in enumerate(records) if r["source"] == "stdout" and r["text"] == "stdout 1"
    ]
    idx_err1 = [
        i for i, r in enumerate(records) if r["source"] == "stderr" and r["text"] == "stderr 1"
    ]
    idx_agent = [i for i, r in enumerate(records) if r["source"] == "agent"]
    idx_out2 = [
        i for i, r in enumerate(records) if r["source"] == "stdout" and r["text"] == "stdout 2"
    ]
    idx_tb = [
        i
        for i, r in enumerate(records)
        if r["source"] == "stderr" and "RuntimeError: boom after agent turn" in r["text"]
    ]
    assert len(idx_out1) == 1
    assert len(idx_err1) == 1
    assert len(idx_agent) == 1
    assert len(idx_out2) == 1
    assert len(idx_tb) == 1
    assert idx_out1[0] < idx_err1[0] < idx_agent[0] < idx_out2[0] < idx_tb[0]

    agent_entry = records[idx_agent[0]]
    assert agent_entry["turn_index"] == 0
    assert agent_entry["provider"] == "mock"
    assert agent_entry["status"] == "completed"
    assert agent_entry["text"].startswith("Turn 1 (mock) · completed · ")

    # Verify REST GET /runs/{run_id}/nodes/{node_id}/logs/all matches exact sequence and supports after_seq.
    app = create_app(tmp_path)

    async def _check_api() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/runs/{run_id}/nodes/agent_fail/logs/all")
            assert resp.status_code == 200
            body = resp.json()
            assert body["ordered"] is True
            assert body["next_seq"] == len(records)
            assert [e["seq"] for e in body["entries"]] == seqs
            assert [e["source"] for e in body["entries"]] == [r["source"] for r in records]

            mid = records[idx_agent[0]]["seq"]
            resp_after = await client.get(
                f"/runs/{run_id}/nodes/agent_fail/logs/all?after_seq={mid}"
            )
            assert resp_after.status_code == 200
            after_body = resp_after.json()
            assert after_body["ordered"] is True
            assert after_body["next_seq"] == len(records)
            assert all(e["seq"] > mid for e in after_body["entries"])
            assert any(e["text"] == "stdout 2" for e in after_body["entries"])

    asyncio.run(_check_api())


def test_local_executor_large_no_newline_line_and_midline_raw_fd_write(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Large >100 KiB lines without newlines and mid-line raw FD 1 writes never fail or leak framing."""
    import json

    _create_mux_fixture_pack(tmp_path)
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda _: True)  # type: ignore[attr-defined]

    node_dir = tmp_path / ".plynx" / "runs" / "r_huge" / "nodes" / "huge"
    logs_dir = tmp_path / ".plynx" / "runs" / "r_huge" / "logs"

    executor = LocalExecutor(tmp_path)
    res = asyncio.run(
        executor.run(
            ExecutionRequest(
                run_id="r_huge",
                node_id="huge",
                op="mux_pack/ops:HugeAndRawFdOp",
                attempt=1,
                node_dir=node_dir,
                inputs=InputsManifest(),
            )
        )
    )
    assert res.status == NodeStatus.SUCCESS, res.error

    stdout_text = (logs_dir / "huge.stdout.log").read_text(encoding="utf-8")
    stderr_text = (logs_dir / "huge.stderr.log").read_text(encoding="utf-8")
    assert "\x1ePLYNX:" not in stdout_text
    assert "\x1ePLYNX:" not in stderr_text
    assert "raw-prefix" in stdout_text
    assert "framed-after-raw" in stdout_text
    assert stdout_text.count("A") == 110_000
    assert stdout_text.count("B") == 110_000
    assert stderr_text.count("E") == 110_000

    records = [
        json.loads(line)
        for line in (logs_dir / "huge.combined.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    out_texts = [r["text"] for r in records if r["source"] == "stdout"]
    err_texts = [r["text"] for r in records if r["source"] == "stderr"]
    assert "raw-prefix" in out_texts
    assert "framed-after-raw" in out_texts
    assert out_texts.index("raw-prefix") < out_texts.index("framed-after-raw")
    assert "".join(out_texts).count("A") == 110_000
    assert "".join(out_texts).count("B") == 110_000
    assert "".join(err_texts).count("E") == 110_000
