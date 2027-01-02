"""Tests for saved items: the SDK helper, the items hash, and which items each action keeps."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Never

import httpx
import pytest
from plynx.api_models import NodeStatus, RunState, RunStatus
from plynx.cas import (
    CleanResult,
    clean,
    compute_items_hash,
    delete_finished_items,
    enforce_cache_budget,
    items_hash_parts,
)
from plynx.engine import ExecutionRequest, LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.reset import apply_reset, plan_reset
from plynx.registry.pack_registry import PackRegistry
from plynx.server.app import create_app
from plynx.store import RunStore
from plynx.store.node_reset import JOURNAL, ResetApplication
from plynx.workflow.models import parse_workflow_yaml
from plynx_sdk import SavedItems, saved_items
from plynx_sdk.protocol import (
    ITEMS_CONTEXT_ENV,
    ITEMS_DIR_ENV,
    ITEMS_FILENAME,
    GraphEditPolicy,
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    ResultDirectoryValue,
    ResultManifest,
    ScalarValue,
)

# ``plynx_sdk.saved_items`` is the function, so fetch the module that holds its state.
items_module = importlib.import_module("plynx_sdk.saved_items")

# ---------------------------------------------------------------------------
# SDK
# ---------------------------------------------------------------------------


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., SavedItems]:
    """Open items as an operation of a run does, once per simulated process."""
    node_dir = tmp_path / ".plynx" / "runs" / "r1" / "nodes" / "batch"
    (node_dir / "workdir").mkdir(parents=True)
    monkeypatch.chdir(node_dir / "workdir")

    def _open(total: int | None = None, **changes: Any) -> SavedItems:
        for items in items_module._opened.values():
            if items._shared_lock is not None:
                items._shared_lock.close()
        items_module._opened.clear()
        folder = tmp_path / ".plynx" / "cache" / "items" / ("a" * 64)
        owner = items_module.read_json_object(folder / "owner.json").get("token")
        context = {
            "run_id": "r1",
            "node_id": "batch",
            "node_dir": str(node_dir),
            "workspace_root": str(tmp_path),
            "hash": "a" * 64,
            "parts": {"code": "1"},
            "owner_token": owner,
            "provider": "mock",
            "model": "m1",
        } | changes
        monkeypatch.setenv(ITEMS_DIR_ENV, str(folder))
        monkeypatch.setenv(ITEMS_CONTEXT_ENV, json.dumps(context))
        return saved_items(total)

    return _open


@pytest.fixture(autouse=True)
def _forget_open_folders() -> Any:
    yield
    for items in items_module._opened.values():
        if items._shared_lock is not None:
            items._shared_lock.close()
    items_module._opened.clear()


def _pointer(root: Path) -> dict[str, Any]:
    path = root / ".plynx" / "runs" / "r1" / "nodes" / "batch" / "items.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def test_outside_a_run_items_use_a_temporary_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(ITEMS_DIR_ENV, raising=False)
    first, second = saved_items(total=2), saved_items()
    key = first.key("video", 1)

    assert key not in first
    assert first.save_json(key, {"score": 1}) == {"score": 1}
    assert key in first and first.load_json(key) == {"score": 1}
    assert key not in second

    Path("a.bin").write_bytes(b"data")
    file_key = first.key("file")
    first.save_file(file_key, "a.bin")
    Path("a.bin").write_bytes(b"changed")  # The item is a copy, so this is allowed.
    assert first.load_file(file_key, "out/b.bin").read_bytes() == b"data"

    folder = first._folder
    del first
    assert not folder.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.bin", "out"]


def test_keys_depend_on_every_part() -> None:
    key = SavedItems.key
    base = key("video", 1, {"a": 1, "b": [True, None]})
    assert base == key("video", 1, {"b": [True, None], "a": 1})
    assert len({base, key("video", 2, {"a": 1}), key("video1"), key("video", "1"), key(1)}) == 5
    with pytest.raises(ValueError, match="at least one part"):
        key()
    with pytest.raises(TypeError):
        key(Path("a"))
    with pytest.raises(ValueError):
        key(float("nan"))


def test_wrong_keys_and_kinds_are_rejected(opened: Callable[..., SavedItems]) -> None:
    items = opened()
    for bad in ("../../x", "video 1", ""):
        with pytest.raises(ValueError, match=r"items\.key"):
            items.save_json(bad, 1)
        with pytest.raises(ValueError, match=r"items\.key"):
            bad in items  # noqa: B015
    key = items.key("a")
    for load in (items.load_json, lambda k: items.load_file(k, "x")):
        with pytest.raises(KeyError):
            load(key)
    items.save_json(key, None)
    assert key in items and items.load_json(key) is None
    Path("f").write_bytes(b"1")
    with pytest.raises(ValueError, match="other kind"):
        items.save_file(key, "f")
    with pytest.raises(FileNotFoundError):
        items.save_file(items.key("b"), "missing")
    with pytest.raises(TypeError):
        items.save_json(items.key("c"), {1, 2})
    assert items.key("b") not in items and items.key("c") not in items


def test_saved_value_is_the_same_on_the_first_run_and_on_a_retry(
    opened: Callable[..., SavedItems],
) -> None:
    items = opened()
    key = items.key("a")
    first = items.save_json(key, {"pair": (1, 2), 3: "é"})
    assert first == {"pair": [1, 2], "3": "é"} == opened().load_json(key)


def test_items_are_found_by_the_next_process(
    tmp_path: Path, opened: Callable[..., SavedItems]
) -> None:
    items = opened(total=3)
    keys = [items.key(n) for n in range(3)]
    Path("image.png").write_bytes(b"png")
    items.save_json(keys[0], 0)
    items.save_file(keys[1], "image.png")
    pointer = _pointer(tmp_path)
    assert pointer == {
        "schema": 1,
        "folder": f".plynx/cache/items/{'a' * 64}",
        "shared": True,
        "hash": "a" * 64,
        "parts": {"code": "1"},
        "total": 3,
        "done": 2,
    }
    folder = tmp_path / pointer["folder"]
    assert json.loads((folder / f"{keys[0]}.json").read_bytes()) == {
        "provider": "mock",
        "model": "m1",
        "value": 0,
    }
    assert json.loads((folder / f"{keys[1]}.meta").read_bytes()) == {
        "provider": "mock",
        "model": "m1",
    }

    again = opened(total=3)
    assert [key in again for key in keys] == [True, True, False]
    # The previous attempt left its own link at this path.
    assert again.load_file(keys[1], "image.png").read_bytes() == b"png"
    items_module.finish_saved_items()
    assert _pointer(tmp_path)["done"] == 2


def test_a_saved_file_is_a_read_only_hardlink(opened: Callable[..., SavedItems]) -> None:
    items = opened()
    key = items.key("a")
    source = Path("a.bin")
    source.write_bytes(b"data")
    items.save_file(key, source)
    items.save_file(key, source)  # Saving the same file twice leaves no temporary file.
    loaded = items.load_file(key, "copy.bin")

    assert source.stat().st_ino == loaded.stat().st_ino
    assert loaded.stat().st_nlink == 3
    assert not source.stat().st_mode & 0o222
    assert not list(items._folder.glob(".tmp.*"))


def test_a_file_outside_the_node_is_copied(
    tmp_path: Path, opened: Callable[..., SavedItems]
) -> None:
    items = opened()
    external = tmp_path / "user.mp4"
    external.write_bytes(b"video")
    items.save_file(items.key("a"), external)
    Path("link.mp4").symlink_to(external)
    items.save_file(items.key("b"), "link.mp4")

    assert external.stat().st_nlink == 1
    external.write_bytes(b"edited")
    assert items.load_file(items.key("a"), "a.mp4").read_bytes() == b"video"
    assert items.load_file(items.key("b"), "b.mp4").read_bytes() == b"video"


def test_files_are_copied_where_links_are_unsupported(
    opened: Callable[..., SavedItems], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _no_link(*_: object) -> Never:
        raise OSError("links are unsupported")

    monkeypatch.setattr(items_module.os, "link", _no_link)
    items = opened()
    Path("a.bin").write_bytes(b"data")
    items.save_file(items.key("a"), "a.bin")
    loaded = items.load_file(items.key("a"), "b.bin")
    assert loaded.read_bytes() == b"data" and loaded.stat().st_nlink == 1


def test_leftover_temporary_files_do_not_count_and_are_removed(
    tmp_path: Path, opened: Callable[..., SavedItems]
) -> None:
    folder = opened()._folder
    leftover = folder / ".tmp.0123"
    leftover.write_bytes(b"half")
    items = opened()
    assert not leftover.exists()
    assert items.key("a") not in items


def test_a_locked_or_retaken_folder_gives_a_private_one(
    tmp_path: Path, opened: Callable[..., SavedItems]
) -> None:
    shared = opened()
    key = shared.key("a")
    shared.save_json(key, 1)
    folder = shared._folder

    # Another owner took the folder after the engine looked at it.
    private = opened(owner_token="earlier")
    assert private._folder != folder and key not in private
    assert _pointer(tmp_path)["shared"] is False
    assert _pointer(tmp_path)["folder"] == ".plynx/runs/r1/nodes/batch/items"
    private.save_json(private.key("b"), 2)
    # The node keeps its private items, although the shared folder is free now.
    assert opened().load_json(key=private.key("b")) == 2
    items_module.shutil.rmtree(private._folder)

    lock = items_module.try_lock(items_module.items_lock_path(folder))
    assert lock is not None
    assert items_module.try_lock(items_module.items_lock_path(folder)) is None
    assert opened()._folder != folder
    lock.close()


def test_threads_and_later_calls_share_one_folder_and_count(
    tmp_path: Path, opened: Callable[..., SavedItems]
) -> None:
    items = opened(total=40)
    assert saved_items(total=10) is items
    barrier = threading.Barrier(8)

    def _save(n: int) -> None:
        if n < 8:
            barrier.wait()
        items.save_json(items.key(n), n)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(_save, range(40)))
    assert (_pointer(tmp_path)["done"], _pointer(tmp_path)["total"]) == (40, 50)
    saved_items()
    assert _pointer(tmp_path)["total"] is None


def test_the_count_includes_found_items_before_the_next_save(
    tmp_path: Path, opened: Callable[..., SavedItems], monkeypatch: pytest.MonkeyPatch
) -> None:
    items = opened(total=300)
    keys = [items.key(n) for n in range(200)]
    for key in keys:
        (items._folder / f"{key}.json").write_text('{"value": 1}', encoding="utf-8")

    written: list[int] = []
    write_json = items_module._write_json

    def _count_writes(path: Path, data: dict[str, Any], **options: Any) -> None:
        write_json(path, data, **options)
        # Timers of earlier tests can still write to their own folders.
        if path.name == ITEMS_FILENAME and path.parent == again._node_dir:
            written.append(data["done"])

    again = opened(total=300)
    monkeypatch.setattr(items_module, "_write_json", _count_writes)
    started = time.monotonic()
    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(again.__contains__, keys))
    # The operation now works on a slow item. Nothing is saved, and a kill skips the last write.
    while _pointer(tmp_path)["done"] != 200 and time.monotonic() - started < 10:
        time.sleep(0.02)
    elapsed = time.monotonic() - started

    assert _pointer(tmp_path)["done"] == 200
    # Writes are at least one interval apart.
    assert len(written) <= 1 + elapsed / items_module._POINTER_INTERVAL

    # A later group of lookups is written as well.
    late = again.key("late")
    (again._folder / f"{late}.json").write_text('{"value": 1}', encoding="utf-8")
    again._pointer_written = time.monotonic()
    assert late in again
    started = time.monotonic()
    while _pointer(tmp_path)["done"] != 201 and time.monotonic() - started < 10:
        time.sleep(0.02)
    assert _pointer(tmp_path)["done"] == 201


# ---------------------------------------------------------------------------
# Items hash
# ---------------------------------------------------------------------------


def _items_hash(own: dict[str, str] | None = None, **changes: Any) -> str:
    inputs = {
        "doc": InputFileValue(path="inputs/doc/a.txt", sha256="33" * 32, size_bytes=3),
        "frames": InputDirectoryValue(path="inputs/frames", tree_sha256="44" * 32),
        "prompt": ScalarValue(value="hello"),
        "provider": ScalarValue(value="mock"),
        "model": ScalarValue(value="m1"),
    } | changes.pop("inputs", {})
    manifest = InputsManifest(
        inputs=inputs,
        checkpoint_answers=changes.pop("answers", {}),
        allow_graph_edits=changes.pop("policy", None),
    )
    sources = {
        "op_entrypoint": "pack/ops:Batch",
        "file_sha256": "11" * 32,
        "uv_lock_sha256": "22" * 32,
    } | changes
    return compute_items_hash(items_hash_parts(inputs=manifest, own_agent_config=own, **sources))


def test_items_hash_covers_what_the_cache_key_covers_except_answers() -> None:
    base = _items_hash()
    assert _items_hash(answers={"cp_0": "yes"}) == base
    assert _items_hash(policy=GraphEditPolicy.FORBIDDEN) == base
    changed = [
        _items_hash(op_entrypoint="pack/ops:Other"),
        _items_hash(file_sha256="aa" * 32),
        _items_hash(uv_lock_sha256="bb" * 32),
        _items_hash(policy=GraphEditPolicy.CONFIRM),
        _items_hash(inputs={"prompt": ScalarValue(value="bye")}),
        _items_hash(
            inputs={"doc": InputFileValue(path="inputs/a", sha256="55" * 32, size_bytes=3)}
        ),
        _items_hash(inputs={"frames": InputDirectoryValue(path="inputs/f", tree_sha256="66" * 32)}),
        # Without an agent, these ports are ordinary inputs.
        _items_hash(inputs={"provider": ScalarValue(value="codex")}),
    ]
    assert len({base, *changed}) == len(changed) + 1


def test_items_hash_uses_only_the_provider_and_model_set_on_the_operation() -> None:
    other = {"provider": ScalarValue(value="codex"), "model": ScalarValue(value="m2")}
    assert _items_hash({}) == _items_hash({}, inputs=other)
    assert _items_hash({"provider": "mock"}) == _items_hash({"provider": "mock"}, inputs=other)
    hashes = [{}, {"provider": "mock"}, {"provider": "codex"}, {"model": "mock"}]
    assert len({_items_hash(own) for own in hashes}) == 4


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

OPS = '''from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import TypedDict

from plynx_sdk import AgentOp, Directory, Op, saved_items

CONTROL = Path(os.environ["BATCH_CONTROL"])


def _work(n: int) -> None:
    """Record the item, then do what the test asks for. Nothing here changes the hash."""
    control = json.loads((CONTROL / "control.json").read_text(encoding="utf-8"))
    if n == control.get("fail_at"):
        raise RuntimeError(f"quota reached at item {n}")
    if n == control.get("kill_at"):
        # Die between writing the temporary file and giving it its final name.
        sys.modules["plynx_sdk.saved_items"]._replace = lambda *_: os._exit(9)
    if n == control.get("block_at"):
        try:
            (CONTROL / "blocked").touch(exist_ok=False)
        except FileExistsError:
            pass
        else:
            while not (CONTROL / "release").exists():
                time.sleep(0.01)
    with (CONTROL / "calls").open("a", encoding="utf-8") as handle:
        handle.write(f"{n}\\n")


def _control(name: str) -> object:
    return json.loads((CONTROL / "control.json").read_text(encoding="utf-8")).get(name)


class JsonBatch(Op):
    TITLE = "JSON batch"

    class Outputs(TypedDict):
        values: list

    def run(self, count: int = 6, prompt: str = "p") -> Outputs:
        items = saved_items(total=count)
        values = []
        for n in range(count):
            key = items.key(n, prompt)
            if key in items:
                values.append(items.load_json(key))
                continue
            if n in (_control("skip") or []):
                continue
            _work(n)
            values.append(items.save_json(key, n))
        if _control("ask"):
            self.checkpoint("Accept the partial result?", ["Accept"])
        return {"values": values}


class FileBatch(Op):
    TITLE = "File batch"

    class Outputs(TypedDict):
        images: Directory

    def run(self, count: int = 6, prompt: str = "p") -> Outputs:
        items = saved_items(total=count)
        folder = Path("images")
        folder.mkdir(exist_ok=True)
        for n in range(count):
            path = folder / f"{n}.bin"
            key = items.key(n, prompt)
            if key in items:
                items.load_file(key, path)
                continue
            _work(n)
            path.write_bytes(f"{prompt} {n}".encode())
            items.save_file(key, path)
        return {"images": folder}


class AgentBatch(AgentOp):
    TITLE = "Agent batch"

    class Outputs(TypedDict):
        values: list

    def run(self, provider: str = "default", model: str = "") -> Outputs:
        items = saved_items(total=6)
        values = []
        for n in range(6):
            key = items.key(n)
            if key not in items:
                _work(n)
                items.save_json(key, provider)
            values.append(items.load_json(key))
        return {"values": values}


class Plain(Op):
    TITLE = "No saved items"

    class Outputs(TypedDict):
        text: str

    def run(self, text: str = "a") -> Outputs:
        return {"text": text[:1]}
'''


class Batch:
    """A workspace whose operation behaves as ``control`` says."""

    def __init__(self, root: Path, control_dir: Path) -> None:
        self.root = root
        self.control_dir = control_dir
        self.store = RunStore(root)
        self.ops = root / "custom_packs" / "batch_pack" / "src" / "batch_pack" / "ops.py"
        self.control()

    def control(self, **values: Any) -> None:
        (self.control_dir / "control.json").write_text(json.dumps(values), encoding="utf-8")

    def calls(self) -> list[int]:
        """Return the items processed since the last call."""
        path = self.control_dir / "calls"
        if not path.exists():
            return []
        numbers = [int(line) for line in path.read_text(encoding="utf-8").split()]
        path.unlink()
        return numbers

    def scheduler(self) -> Scheduler:
        return Scheduler(self.store, LocalExecutor(self.root), PackRegistry(self.root))

    async def run_async(self, op: str = "JsonBatch", inputs: str = "", **options: Any) -> RunState:
        content = (
            "version: 1\nname: batch\nnodes:\n"
            "  source: {op: 'batch_pack/ops:Plain', inputs: {text: abc}}\n"
            f"  batch: {{op: 'batch_pack/ops:{op}', inputs: {{{inputs}}}}}\n"
        ).encode()
        return await self.scheduler().run(
            parse_workflow_yaml(content),
            workflow_bytes=content,
            options=SchedulerOptions(non_interactive=True, poll_interval=0.01, **options),
        )

    def run(self, op: str = "JsonBatch", inputs: str = "", **options: Any) -> RunState:
        return asyncio.run(self.run_async(op, inputs, **options))

    def resume(self, run_id: str, **options: Any) -> RunState:
        # ``plynx resume`` passes no_cache=None, which usually becomes True.
        options = {"no_cache": None} | options
        return asyncio.run(
            self.scheduler().resume(
                run_id,
                options=SchedulerOptions(non_interactive=True, poll_interval=0.01, **options),
            )
        )

    def reset(self, run_id: str, node_id: str, **overrides: Any) -> str:
        registry = PackRegistry(self.root)
        edits = {key.replace("__", "."): value for key, value in overrides.items()}
        plan = plan_reset(self.store, registry, run_id, [node_id], overrides=edits)
        apply_reset(self.store, registry, run_id, [node_id], plan.plan_id, overrides=edits)
        return plan.plan_id

    def node_dir(self, run_id: str, node_id: str = "batch") -> Path:
        return self.store.node_dir(run_id, node_id)

    def pointer(self, run_id: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.node_dir(run_id) / "items.json").read_bytes())
        return data

    def folder(self, run_id: str) -> Path:
        return self.root / str(self.pointer(run_id)["folder"])

    def folders(self) -> list[Path]:
        parent = self.root / ".plynx" / "cache" / "items"
        return [path for path in parent.iterdir() if path.is_dir()] if parent.is_dir() else []

    def log(self, run_id: str) -> str:
        path = self.store.run_dir(run_id) / "logs" / "batch.stdout.log"
        return path.read_text(encoding="utf-8")

    def output(self, state: RunState) -> Any:
        assert state.status == RunStatus.SUCCESS, state.nodes["batch"].error
        raw = (self.node_dir(state.id) / "result.json").read_bytes()
        outputs = ResultManifest.from_json(raw).outputs
        if "values" in outputs:
            value = outputs["values"]
            assert isinstance(value, ScalarValue)
            return value.value
        tree = outputs["images"]
        assert isinstance(tree, ResultDirectoryValue)
        return tree


@pytest.fixture
def batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Batch:
    root, control = tmp_path / "ws", tmp_path / "control"
    source = root / "custom_packs" / "batch_pack" / "src" / "batch_pack"
    source.mkdir(parents=True)
    control.mkdir()
    (source / "__init__.py").write_text("", encoding="utf-8")
    (source / "ops.py").write_text(OPS, encoding="utf-8")
    (source.parents[1] / "pyproject.toml").write_text(
        '[project]\nname = "batch-pack"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda _: True)
    monkeypatch.setenv("BATCH_CONTROL", str(control))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    return Batch(root, control)


async def _until(path: Path) -> None:
    deadline = time.monotonic() + 30
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} did not appear"
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("op", ["JsonBatch", "FileBatch"])
def test_retry_after_a_failure_runs_only_missing_items(batch: Batch, op: str) -> None:
    batch.control(fail_at=100)
    failed = batch.run(op, "count: 400")
    assert failed.status == RunStatus.FAILED
    assert failed.nodes["batch"].error == "RuntimeError: quota reached at item 100"
    assert batch.calls() == list(range(100))
    pointer = batch.pointer(failed.id)
    assert (pointer["done"], pointer["total"], pointer["shared"]) == (100, 400, True)

    batch.control()
    done = batch.resume(failed.id)
    assert batch.calls() == list(range(100, 400))
    output = batch.output(done)
    if op == "JsonBatch":
        assert output == list(range(400))
    else:
        assert len(output.entries) == 400
        blobs = batch.root / ".plynx" / "cache" / "blobs"
        for entry in output.entries:
            blob = blobs / entry.sha256[:2] / entry.sha256
            work = batch.node_dir(done.id) / "workdir" / "images" / entry.path
            # The work file and the blob are the saved item, one file on disk.
            assert blob.stat().st_ino == work.stat().st_ino
            # The result is in the node cache, so the third link is gone.
            assert blob.stat().st_nlink == 2
            assert os.name == "nt" or not blob.stat().st_mode & 0o222
    assert batch.pointer(done.id)["done"] == 400


def test_a_lock_file_made_by_the_first_environment_build_keeps_items(
    batch: Batch, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resolve = LocalExecutor._resolve_child_env

    async def with_environment(
        self: LocalExecutor, pack_name: str, pack_dir: Path
    ) -> tuple[bool, Path | None, dict[str, str]]:
        python, _, env = await resolve(self, pack_name, pack_dir)
        return python, tmp_path / "env", env

    async def build(
        self: LocalExecutor, request: ExecutionRequest, pack_dir: Path, *_: Any
    ) -> tuple[bool, str | None]:
        (pack_dir / "uv.lock").write_text("version = 1\n", encoding="utf-8")  # as uv sync does
        return True, None

    monkeypatch.setattr(LocalExecutor, "_resolve_child_env", with_environment)
    monkeypatch.setattr(LocalExecutor, "_ensure_environment", build)
    batch.control(fail_at=3)
    failed = batch.run("JsonBatch", "count: 5")
    assert batch.calls() == [0, 1, 2]

    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [3, 4]


@pytest.mark.parametrize("op", ["JsonBatch", "FileBatch"])
def test_retry_after_a_cancel_runs_only_missing_items(batch: Batch, op: str) -> None:
    batch.control(block_at=100)

    async def _cancel() -> RunState:
        cancel = asyncio.Event()
        task = asyncio.create_task(batch.run_async(op, "count: 400", cancel_event=cancel))
        await _until(batch.control_dir / "blocked")
        cancel.set()
        return await task

    canceled = asyncio.run(_cancel())
    assert canceled.status == RunStatus.CANCELED
    assert batch.calls() == list(range(100))
    assert batch.pointer(canceled.id)["done"] == 100

    batch.control()
    done = batch.resume(canceled.id)
    assert done.status == RunStatus.SUCCESS
    assert batch.calls() == list(range(100, 400))


@pytest.mark.parametrize("op", ["JsonBatch", "FileBatch"])
def test_a_process_killed_during_a_save_leaves_no_finished_item(batch: Batch, op: str) -> None:
    batch.control(kill_at=3)
    failed = batch.run(op)
    assert failed.nodes["batch"].exit_code == 9
    assert batch.calls() == [0, 1, 2, 3]
    folder = batch.folder(failed.id)
    assert len(list(folder.glob(".tmp.*"))) == 1
    assert len([p for p in folder.iterdir() if p.suffix in (".json", ".file")]) == 3 + 1  # owner

    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [3, 4, 5]
    assert not list(folder.glob(".tmp.*"))


def test_a_new_run_with_the_same_hash_continues_a_failed_one(batch: Batch) -> None:
    batch.control(fail_at=2)
    batch.run()
    batch.calls()
    batch.control()
    assert batch.run().status == RunStatus.SUCCESS
    assert batch.calls() == [2, 3, 4, 5]
    # The node succeeded, so its cached result is used and nothing runs.
    assert batch.run().nodes["batch"].cache_hit
    assert batch.calls() == []


def test_changed_input_starts_empty_and_the_log_says_why(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run("FileBatch", "prompt: one")
    old = batch.pointer(failed.id)["hash"]
    batch.calls()
    batch.control()
    # The files of the first attempt are still in workdir/ under the same names.
    done = batch.resume(failed.id, run_inputs={"batch.prompt": "two"})
    assert done.status == RunStatus.SUCCESS, done.nodes["batch"].error
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    assert "Changed: input prompt\n" in batch.log(done.id)
    assert batch.pointer(done.id)["hash"] != old
    # The items of the first prompt are unchanged.
    old_folder = batch.store.items_dir(old)
    assert sorted(p.read_bytes() for p in old_folder.glob("*.file")) == [
        f"one {n}".encode() for n in range(4)
    ]


def test_changed_code_and_dependencies_start_empty_and_the_log_says_why(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run("FileBatch")
    batch.calls()
    batch.ops.write_text(OPS + "\nVERSION = 2\n", encoding="utf-8")
    batch.resume(failed.id)
    assert batch.calls() == [0, 1, 2, 3]
    assert batch.log(failed.id).count("Saved items:") == 1
    assert "Changed: code\n" in batch.log(failed.id)

    project = batch.ops.parents[2] / "pyproject.toml"
    project.write_text(project.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    batch.resume(failed.id)
    assert batch.calls() == [0, 1, 2, 3]
    assert "Changed: dependencies\n" in batch.log(failed.id)


def _wired(batch: Batch, op: str = "JsonBatch") -> RunState:
    batch.control(fail_at=4)
    failed = batch.run(op, "prompt: $source.text")
    assert failed.status == RunStatus.FAILED and batch.calls() == [0, 1, 2, 3]
    batch.control()
    return failed


def test_upstream_reset_with_the_same_output_keeps_items(batch: Batch) -> None:
    failed = _wired(batch)
    batch.reset(failed.id, "source", source__text="another")  # Both start with "a".
    done = batch.resume(failed.id)
    assert batch.calls() == [4, 5]
    assert batch.output(done) == list(range(6))
    assert "Saved items:" not in batch.log(done.id)


def test_upstream_reset_with_another_output_starts_empty(batch: Batch) -> None:
    failed = _wired(batch)
    batch.reset(failed.id, "source", source__text="new")
    batch.resume(failed.id)
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    assert "Changed: input prompt\n" in batch.log(failed.id)


def test_reset_of_the_node_starts_over_and_a_later_retry_keeps_new_items(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    batch.calls()
    folder = batch.folder(failed.id)
    reset_id = batch.reset(failed.id, "batch")
    archived = batch.node_dir(failed.id) / "attempts" / reset_id / "items"
    assert not folder.exists() and len(list(archived.glob("*.json"))) == 4 + 1

    batch.control(fail_at=3)
    batch.resume(failed.id)
    assert batch.calls() == [0, 1, 2]
    # The node still bypasses the cache here, which must not empty the folder.
    assert batch.store.reset_execution_state(failed.id)[0] == {"batch"}
    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [3, 4, 5]


def test_upstream_reset_after_a_reset_of_the_node_keeps_the_new_items(batch: Batch) -> None:
    failed = _wired(batch)
    batch.reset(failed.id, "batch")
    batch.control(fail_at=3)
    batch.resume(failed.id)
    assert batch.calls() == [0, 1, 2]
    # The node still bypasses the cache, but it has already started over.
    batch.reset(failed.id, "source")
    assert batch.store.reset_execution_state(failed.id)[0] == {"batch", "source"}
    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [3, 4, 5]


def test_upstream_reset_before_the_node_started_over_still_starts_it_over(batch: Batch) -> None:
    batch.control(fail_at=4)
    batch.run("JsonBatch", "prompt: two")
    failed = batch.run("JsonBatch", "prompt: one")
    batch.calls()
    batch.control()
    batch.reset(failed.id, "batch", batch__prompt="two")
    batch.reset(failed.id, "source")
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [0, 1, 2, 3, 4, 5]


def test_reset_with_an_edit_ignores_items_that_exist_for_the_new_input(batch: Batch) -> None:
    batch.control(fail_at=4)
    batch.run("JsonBatch", "prompt: two")
    failed = batch.run("JsonBatch", "prompt: one")
    batch.calls()
    batch.control()
    batch.reset(failed.id, "batch", batch__prompt="two")
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    assert not (batch.node_dir(failed.id) / ".items.discarded").exists()


def test_no_cache_run_starts_over_once(batch: Batch) -> None:
    batch.control(fail_at=4)
    batch.run()
    batch.calls()
    batch.control(fail_at=3)
    failed = batch.run(no_cache=True)
    assert batch.calls() == [0, 1, 2]
    batch.control(fail_at=5)
    batch.resume(failed.id)
    assert batch.calls() == [3, 4]
    batch.control()
    assert batch.resume(failed.id, no_cache=True).status == RunStatus.SUCCESS
    assert batch.calls() == [5]


@pytest.mark.parametrize("boundary", ["archive_items", "commit_state"])
def test_interrupted_reset_is_finished(batch: Batch, boundary: str) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    batch.calls()
    folder = batch.folder(failed.id)

    def _interrupt(*_: object) -> Never:
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ResetApplication, boundary, _interrupt)
        with pytest.raises(KeyboardInterrupt):
            batch.reset(failed.id, "batch")
    assert (batch.store.run_dir(failed.id) / JOURNAL).is_file()
    assert folder.exists() == (boundary == "archive_items")
    if boundary == "commit_state":
        # Another run can use the hash before the reset is recovered.
        other = batch.run()
        assert other.status == RunStatus.FAILED and batch.calls() == [0, 1, 2, 3]

    batch.store.recover_reset(failed.id)
    assert not (batch.store.run_dir(failed.id) / JOURNAL).exists()
    archived = list(batch.node_dir(failed.id).glob("attempts/*/items"))
    assert len(archived) == 1 and len(list(archived[0].glob("*.json"))) == 4 + 1
    assert folder.exists() == (boundary == "commit_state")
    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [0, 1, 2, 3, 4, 5]


def test_accepting_a_partial_result_keeps_finished_items(batch: Batch) -> None:
    batch.control(ask=True)
    waiting = batch.run()
    assert waiting.status == RunStatus.WAITING_FOR_USER
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    done = batch.resume(waiting.id, answers={"batch.cp_0": "Accept"})
    assert batch.output(done) == list(range(6))
    assert batch.calls() == []


# ---------------------------------------------------------------------------
# Cleanup: what it keeps
# ---------------------------------------------------------------------------


def _age(folder: Path, days: float = 30) -> None:
    then = time.time() - days * 86400
    for path in (folder / "owner.json", folder):
        os.utime(path, (then, then))


def _clean_dry_and_real(batch: Batch, **options: Any) -> CleanResult:
    """Check that a dry run changes nothing and reports what the next real run does."""
    items = batch.store.plynx_dir / "cache" / "items"
    before = sorted(items.rglob("*"))
    planned = clean(batch.root, dry_run=True, **options)
    assert sorted(items.rglob("*")) == before
    done = clean(batch.root, **options)
    assert planned == dataclasses.replace(done, dry_run=True)
    return done


def test_items_of_a_failed_run_survive_cleanup_until_14_days_without_use(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    folder = batch.folder(failed.id)
    _age(folder, 13.9)
    assert _clean_dry_and_real(batch).item_folders_deleted == 0
    batch.run("Plain", "text: other")
    assert folder.is_dir()
    batch.calls()
    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [4, 5]


def test_a_partial_result_keeps_its_items(batch: Batch) -> None:
    batch.control(ask=True, skip=[1, 4])
    waiting = batch.run()
    done = batch.resume(waiting.id, answers={"batch.cp_0": "Accept"})
    assert batch.output(done) == [0, 2, 3, 5]
    assert (batch.pointer(done.id)["done"], batch.pointer(done.id)["total"]) == (4, 6)
    batch.calls()
    # A new run asks again, and needs only the items that failed.
    batch.control(ask=True)
    assert batch.run().status == RunStatus.WAITING_FOR_USER
    assert batch.calls() == [1, 4]


def test_items_without_a_total_are_kept(batch: Batch) -> None:
    batch.ops.write_text(OPS.replace("total=count", ""), encoding="utf-8")
    done = batch.run()
    assert done.status == RunStatus.SUCCESS
    assert batch.folder(done.id).is_dir()


def test_items_of_an_operation_without_a_cache_are_kept(batch: Batch) -> None:
    source = OPS.replace('TITLE = "JSON batch"', 'TITLE = "JSON batch"\n    CACHEABLE = False')
    batch.ops.write_text(source, encoding="utf-8")
    done = batch.run()
    assert done.status == RunStatus.SUCCESS and len(batch.calls()) == 6
    assert batch.folder(done.id).is_dir()
    batch.run()
    assert batch.calls() == []


def test_cleanup_and_other_runs_keep_items_of_a_waiting_node(batch: Batch) -> None:
    batch.control(ask=True)
    waiting = batch.run()
    batch.calls()
    folder = batch.folder(waiting.id)
    _age(folder, 100)
    assert _clean_dry_and_real(batch, days=0).item_folders_deleted == 0
    enforce_cache_budget(batch.root, max_size=0)
    batch.run("Plain")
    # Another run with the same hash succeeds with its private items.
    batch.control()
    other = batch.run()
    assert other.status == RunStatus.SUCCESS and batch.calls() == [0, 1, 2, 3, 4, 5]
    assert not (batch.node_dir(other.id) / "items").exists()
    assert folder.is_dir()

    assert batch.resume(waiting.id, answers={"batch.cp_0": "Accept"}).status == RunStatus.SUCCESS
    assert batch.calls() == []


def test_cleanup_keeps_items_of_a_running_node(batch: Batch) -> None:
    batch.control(block_at=2)

    async def _run() -> RunState:
        # Wired, so that no other node is active while this one is blocked.
        task = asyncio.create_task(batch.run_async(inputs="prompt: $source.text"))
        await _until(batch.control_dir / "blocked")
        (folder,) = batch.folders()
        _age(folder, 100)
        assert _clean_dry_and_real(batch, days=0).item_folders_deleted == 0
        enforce_cache_budget(batch.root, max_size=0)
        assert folder.is_dir()
        (batch.control_dir / "release").touch()
        return await task

    assert batch.output(asyncio.run(_run())) == list(range(6))


@pytest.mark.parametrize("status", [NodeStatus.BUILDING_ENVIRONMENT, NodeStatus.PENDING])
def test_cleanup_keeps_items_of_a_node_that_is_about_to_run(
    batch: Batch, status: NodeStatus
) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    folder = batch.folder(failed.id)
    _age(folder)
    batch.store.update_run_status(failed.id, RunStatus.RUNNING)
    batch.store.update_node_status(failed.id, "batch", status)
    assert _clean_dry_and_real(batch).item_folders_deleted == 0
    batch.store.update_run_status(failed.id, RunStatus.FAILED)
    batch.store.update_node_status(failed.id, "batch", NodeStatus.FAILED)
    assert _clean_dry_and_real(batch).item_folders_deleted == 1


def test_cleanup_keeps_a_locked_folder(batch: Batch) -> None:
    batch.control(fail_at=4)
    folder = batch.folder(batch.run().id)
    _age(folder)
    lock = items_module.try_lock(items_module.items_lock_path(folder))
    assert lock is not None
    assert _clean_dry_and_real(batch).item_folders_deleted == 0
    enforce_cache_budget(batch.root, max_size=0)
    lock.close()
    assert len(list(folder.glob("*.json"))) == 4 + 1


@pytest.mark.parametrize("change", ["used", "waiting"])
def test_cleanup_checks_again_when_it_holds_the_lock(batch: Batch, change: str) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    folder = batch.folder(failed.id)
    _age(folder)

    def _use_then_lock(path: Path) -> Any:
        if change == "used":
            os.utime(folder / "owner.json")
        else:
            batch.store.update_node_status(failed.id, "batch", NodeStatus.WAITING_FOR_USER)
        return items_module.try_lock(path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("plynx.cas.items.try_lock", _use_then_lock)
        assert clean(batch.root).item_folders_deleted == 0
    assert folder.is_dir()


def test_success_leaves_a_folder_that_another_node_took_over(batch: Batch) -> None:
    batch.control(ask=True)
    done = batch.run()
    folder = batch.folder(done.id)
    owner = items_module.read_json_object(folder / "owner.json")
    (folder / "owner.json").write_text(json.dumps(owner | {"run_id": "other"}), encoding="utf-8")
    delete_finished_items(batch.store, batch.node_dir(done.id), done.id, "batch", folder.name)
    assert folder.is_dir()


def test_cleanup_ignores_unknown_names_and_links(batch: Batch, tmp_path: Path) -> None:
    parent = batch.store.items_dir("a" * 64).parent
    (parent / "notes").mkdir(parents=True)
    target = tmp_path / "target"
    target.mkdir()
    (target / "owner.json").write_text("{}", encoding="utf-8")
    (parent / ("b" * 64)).symlink_to(target)
    _age(target)
    os.utime(parent / "notes", (0, 0))
    assert _clean_dry_and_real(batch, days=0).item_folders_deleted == 0
    assert (parent / "notes").is_dir() and (target / "owner.json").is_file()


def test_loading_counts_as_use(tmp_path: Path, opened: Callable[..., SavedItems]) -> None:
    items = opened()
    key = items.key("a")
    items.save_json(key, 1)
    for use in (lambda: items.load_json(key), lambda: key in items):
        _age(items._folder)
        items._touched = 0.0
        use()
        assert time.time() - (items._folder / "owner.json").stat().st_mtime < 60


# ---------------------------------------------------------------------------
# Cleanup: what it deletes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", ["JsonBatch", "FileBatch"])
def test_items_are_deleted_after_success(batch: Batch, op: str) -> None:
    batch.control(fail_at=4)
    failed = batch.run(op)
    batch.control()
    done = batch.resume(failed.id)
    batch.output(done)
    left = list((batch.store.plynx_dir / "cache" / "items").iterdir())
    # Windows keeps the empty lock file of a deleted folder.
    assert [p for p in left if os.name != "nt" or p.suffix != ".lock"] == []
    assert batch.pointer(done.id)["done"] == 6


@pytest.mark.parametrize("status", [RunStatus.FAILED, RunStatus.SUCCESS])
def test_the_end_of_any_run_deletes_abandoned_items(batch: Batch, status: RunStatus) -> None:
    batch.control(fail_at=4)
    abandoned = batch.folder(batch.run("JsonBatch", "prompt: old").id)
    _age(abandoned)
    batch.control(**({"fail_at": 0} if status == RunStatus.FAILED else {}))
    assert batch.run().status == status
    assert not abandoned.exists()


def test_clean_reports_the_space_it_really_frees(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run("FileBatch", f"prompt: {'x' * 5000}")
    folder = batch.folder(failed.id)
    _age(folder)
    small = sum(p.stat().st_size for p in folder.iterdir() if p.suffix != ".file")
    # The work files of the run still use the space of the items.
    result = _clean_dry_and_real(batch)
    assert (result.item_folders_deleted, result.bytes_reclaimed) == (1, small)
    assert not folder.exists()
    assert os.name == "nt" or not items_module.items_lock_path(folder).exists()

    # Now the last links go, with the run.
    with batch.store._connect() as conn:
        conn.execute("UPDATE runs SET created_at=1")
    result = _clean_dry_and_real(batch)
    assert result.runs_deleted == 1 and result.bytes_reclaimed > 4 * 5000


def test_clean_counts_data_once_when_run_items_and_blob_go_together(batch: Batch) -> None:
    source = OPS.replace('TITLE = "File batch"', 'TITLE = "File batch"\n    CACHEABLE = False')
    batch.ops.write_text(source, encoding="utf-8")
    done = batch.run("FileBatch")
    folder = batch.folder(done.id)
    _age(folder)
    with batch.store._connect() as conn:
        conn.execute("UPDATE runs SET created_at=1")
    doomed = (batch.store.run_dir(done.id), folder, batch.store.plynx_dir / "cache" / "blobs")
    files = [path for parent in doomed for path in parent.rglob("*") if path.is_file()]
    unique = {path.stat().st_ino: path.stat().st_size for path in files}
    assert len(files) == len(unique) + 2 * 6  # Work file, saved item and blob are one file.
    result = _clean_dry_and_real(batch)
    assert (result.item_folders_deleted, result.blobs_deleted) == (1, 6)
    assert result.bytes_reclaimed == sum(unique.values())


def test_dry_run_expects_the_owner_run_to_be_deleted_first(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    _age(batch.folder(failed.id))
    # A crash can leave a node status that disagrees with the finished run.
    batch.store.update_node_status(failed.id, "batch", NodeStatus.RUNNING)
    with batch.store._connect() as conn:
        conn.execute("UPDATE runs SET created_at=1")
    result = _clean_dry_and_real(batch)
    assert (result.runs_deleted, result.item_folders_deleted) == (1, 1)


def test_a_folder_that_cannot_be_moved_is_deleted_next_time(batch: Batch) -> None:
    batch.control(fail_at=4)
    folder = batch.folder(batch.run().id)
    _age(folder)
    before = sorted(folder.iterdir())

    def _in_use(*_: object) -> Never:
        raise PermissionError("a file is open")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "rename", _in_use)
        assert clean(batch.root).item_folders_deleted == 0
    assert sorted(folder.iterdir()) == before
    assert clean(batch.root).item_folders_deleted == 1


def test_an_interrupted_deletion_is_finished(batch: Batch) -> None:
    batch.control(fail_at=4)
    folder = batch.folder(batch.run().id)
    leftover = folder.with_name(f"{folder.name}.deleted")
    folder.rename(leftover)
    assert batch.run().status == RunStatus.FAILED
    assert not leftover.exists() and folder.is_dir()


def test_two_runs_at_once_use_separate_folders(batch: Batch) -> None:
    batch.control(block_at=2)

    async def _both() -> tuple[RunState, RunState]:
        first = asyncio.create_task(batch.run_async())
        await _until(batch.control_dir / "blocked")
        second = await batch.run_async(no_cache=True)
        assert batch.calls() == [0, 1, 0, 1, 2, 3, 4, 5]
        (batch.control_dir / "release").touch()
        return await first, second

    first, second = asyncio.run(_both())
    assert first.status == second.status == RunStatus.SUCCESS
    assert batch.calls() == [2, 3, 4, 5]
    assert batch.pointer(first.id)["shared"] is True
    assert batch.pointer(second.id)["shared"] is False
    assert batch.folder(second.id) == batch.node_dir(second.id) / "items"


def test_a_run_keeps_its_items_while_it_waits_for_an_answer(batch: Batch) -> None:
    batch.control(ask=True)
    waiting = batch.run()
    batch.calls()
    folder = batch.folder(waiting.id)

    batch.control(fail_at=4)
    other = batch.run(no_cache=True)
    assert other.status == RunStatus.FAILED
    assert batch.calls() == [0, 1, 2, 3]
    assert batch.pointer(other.id)["shared"] is False and folder.is_dir()
    # A retry continues with the private items, and a reset of this node drops only those.
    batch.control(fail_at=5)
    batch.resume(other.id)
    assert batch.calls() == [4]
    batch.reset(other.id, "batch")
    assert folder.is_dir()
    batch.control()
    assert batch.resume(other.id).status == RunStatus.SUCCESS
    assert batch.calls() == [0, 1, 2, 3, 4, 5]

    assert batch.resume(waiting.id, answers={"batch.cp_0": "Accept"}).status == RunStatus.SUCCESS
    assert batch.calls() == []


def test_reset_leaves_a_folder_that_another_node_took_over(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    batch.control(ask=True)
    waiting = batch.run()
    assert waiting.status == RunStatus.WAITING_FOR_USER
    batch.calls()
    folder = batch.folder(waiting.id)
    assert batch.folder(failed.id) == folder

    batch.reset(failed.id, "batch")
    assert folder.is_dir()
    batch.control()
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    assert batch.resume(waiting.id, answers={"batch.cp_0": "Accept"}).status == RunStatus.SUCCESS
    assert batch.calls() == []


def test_upstream_reset_keeps_private_items(batch: Batch) -> None:
    batch.control(ask=True)
    waiting = batch.run("JsonBatch", "prompt: $source.text")
    assert waiting.status == RunStatus.WAITING_FOR_USER
    batch.calls()
    failed = _wired(batch)
    assert batch.pointer(failed.id)["shared"] is False
    batch.reset(failed.id, "source")
    assert batch.resume(failed.id).status == RunStatus.SUCCESS
    assert batch.calls() == [4, 5]


def test_provider_change_elsewhere_keeps_items_and_on_the_input_starts_over(batch: Batch) -> None:
    config = batch.root / "plynx.yaml"
    config.write_text("agent:\n  provider: claude\n", encoding="utf-8")
    batch.control(fail_at=4)
    failed = batch.run("AgentBatch")
    assert batch.calls() == [0, 1, 2, 3], failed.nodes["batch"].error

    config.write_text("agent:\n  provider: codex\n", encoding="utf-8")
    batch.control(fail_at=5)
    batch.resume(failed.id)
    assert batch.calls() == [4]
    # Each item names the provider that made it.
    records = [
        json.loads(path.read_bytes())
        for path in batch.folder(failed.id).glob("*.json")
        if path.name != "owner.json"
    ]
    assert sorted(record["provider"] for record in records) == ["claude"] * 4 + ["codex"]

    batch.control()
    done = batch.resume(failed.id, run_inputs={"batch.provider": "gemini"})
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    assert batch.output(done) == ["gemini"] * 6
    assert "Changed: input provider\n" in batch.log(failed.id)


def test_operations_without_the_helper_leave_the_same_files(batch: Batch) -> None:
    state = batch.run("Plain", no_cache=True)
    assert state.nodes["batch"].status == NodeStatus.SUCCESS
    assert sorted(path.name for path in batch.node_dir(state.id).iterdir()) == [
        "inputs",
        "inputs.json",
        "outputs.json",
        "result.json",
        "workdir",
    ]
    assert not (batch.root / ".plynx" / "cache" / "items").exists()


def test_a_scratch_run_does_not_touch_saved_items(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run()
    batch.calls()
    batch.control()
    before = {path: path.read_bytes() for path in batch.folder(failed.id).iterdir()}
    code = asyncio.run(
        LocalExecutor(batch.root).run_in_scratch(
            batch.node_dir(failed.id), "batch_pack/ops:JsonBatch"
        )
    )
    assert code == 0 and batch.calls() == [0, 1, 2, 3, 4, 5]
    assert {p: p.read_bytes() for p in batch.folder(failed.id).iterdir()} == before


def test_a_duplicate_continues_with_the_items_of_its_source(batch: Batch) -> None:
    batch.control(fail_at=4)
    failed = batch.run("FileBatch")
    batch.calls()
    batch.control()
    child = batch.store.duplicate_run(failed.id)
    # The copied work files must not block a retry that writes them again.
    done = batch.resume(child, run_inputs={"batch.prompt": "other"})
    assert done.status == RunStatus.SUCCESS, done.nodes["batch"].error
    assert batch.calls() == [0, 1, 2, 3, 4, 5]
    second = batch.store.duplicate_run(failed.id)
    assert batch.resume(second).status == RunStatus.SUCCESS
    assert batch.calls() == [4, 5]


def test_run_state_from_the_server_has_the_saved_item_count(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/test.yaml",
        workflow_bytes=b"version: 1\nname: test\nnodes: {}\n",
        node_ids=["batch", "quiet"],
        status=RunStatus.RUNNING,
    )
    pointer = store.node_dir(run_id, "batch") / ITEMS_FILENAME
    pointer.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(tmp_path)

    async def _get() -> RunState:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(f"/api/v1/runs/{run_id}")
            return RunState.model_validate(response.json())

    for total in (400, None):
        pointer.write_text(json.dumps({"total": total, "done": 100}), encoding="utf-8")
        state = asyncio.run(_get())
        count = state.nodes["batch"].saved_items
        assert count is not None and (count.done, count.total) == (100, total)
        assert state.nodes["quiet"].saved_items is None

    stored = store.get_run_state(run_id)
    assert stored is not None and stored.nodes["batch"].saved_items is None
    for invalid in ("{broken", "[]", "{}", '{"done": "many", "total": 400}'):
        pointer.write_text(invalid, encoding="utf-8")
        assert asyncio.run(_get()).nodes["batch"].saved_items is None
