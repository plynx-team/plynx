"""Tests for Task 4.7: plynx run-node <node_dir> in a scratch copy without touching SQLite."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from plynx.api_models import NodeStatus, RunStatus
from plynx.store import RunStore

ROOT = Path(__file__).resolve().parent.parent
SDK_PATH = ROOT / "packages" / "plynx-sdk"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("CI", None)
    return env


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "plynx.cli", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_clean_env(),
        check=False,
    )


def _create_pack(workspace: Path, pack_name: str, source: str) -> Path:
    pack_dir = workspace / "custom_packs" / pack_name
    src_dir = pack_dir / "src" / pack_name
    src_dir.mkdir(parents=True)
    sdk_posix = SDK_PATH.resolve().as_posix()
    (pack_dir / "pyproject.toml").write_text(
        f"""[project]
name = "{pack_name.replace("_", "-")}"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[tool.uv.sources]
plynx-sdk = {{ path = "{sdk_posix}", editable = true }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/{pack_name}"]
""",
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    ops_file = src_dir / "ops.py"
    ops_file.write_text(source, encoding="utf-8")
    return ops_file


def _create_debug_pack(workspace: Path) -> Path:
    return _create_pack(
        workspace,
        "debug_pack",
        """from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op


class BuggyOp(Op):
    \"\"\"Reads a file input, logs diagnostics, and initially raises.\"\"\"

    TITLE = "Buggy op"
    CACHEABLE = False

    class Outputs(TypedDict):
        text: str

    def run(self, src: Path) -> Outputs:
        content = src.read_text(encoding="utf-8").strip()
        print(f"debug stdout: content={content}", flush=True)
        raise ValueError(f"boom on {content}")
""",
    )


def _write_command(directory: Path, name: str, label: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        command = directory / f"{name}.cmd"
        command.write_text(f"@echo {label}\n", encoding="utf-8")
    else:
        command = directory / name
        command.write_text(f"#!/bin/sh\necho {label}\n", encoding="utf-8")
        command.chmod(0o755)
    return command.resolve()


def test_run_and_replay_resolve_native_commands_per_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = '''from pathlib import Path
import shutil
import subprocess
import sys

from plynx_sdk import op


def lookup(command: str) -> str:
    path = shutil.which(command)
    assert path is not None, f"{command} not found on PATH"
    child = subprocess.check_output(
        [sys.executable, "-c", """
import shutil
import subprocess
import sys

path = shutil.which(sys.argv[1])
assert path == sys.argv[2], (path, sys.argv[2])
print(subprocess.check_output([path], text=True).strip())
""", command, path],
        text=True,
    ).strip()
    result = f"{Path(path).resolve()} => {child}"
    print(result)
    return result


@op(title="Find fixture command")
def detect() -> str:
    return lookup("plynx-test-native")


@op(title="Find fallback command")
def fallback() -> str:
    return lookup("plynx-test-fallback")
'''
    for pack_name in ("first_pack", "second_pack"):
        _create_pack(tmp_path, pack_name, source)
        subprocess.run(["uv", "lock"], cwd=tmp_path / "custom_packs" / pack_name, check=True)
    tools_dir = tmp_path / ".plynx" / "tools"
    first_bin = tools_dir / "first_pack" / "bin"
    second_bin = tools_dir / "second_pack" / "bin"
    host_bin = tmp_path / "host bin"
    first = _write_command(first_bin, "plynx-test-native", "first")
    second = _write_command(second_bin, "plynx-test-native", "second")
    host = _write_command(host_bin, "plynx-test-native", "host")
    fallback = _write_command(host_bin, "plynx-test-fallback", "host-fallback")
    _write_command(first_bin, "uv", "pack-uv")
    _write_command(first_bin, "python", "pack-python")
    monkeypatch.setenv("PATH", str(host_bin), prepend=os.pathsep)

    workflow = tmp_path / "native.yaml"
    workflow.write_text(
        """version: 1
name: native tools
nodes:
  first:
    op: first_pack/ops:detect
  fallback:
    op: first_pack/ops:fallback
  second:
    op: second_pack/ops:detect
""",
        encoding="utf-8",
    )
    store = RunStore(tmp_path)

    def run(*flags: str) -> str:
        result = _run_cli(tmp_path, "run", str(workflow), "--non-interactive", *flags)
        assert result.returncode == 0, result.stdout + result.stderr
        return store.list_runs()[0].id

    def output(run_id: str, node: str) -> str:
        result_path = store.node_dir(run_id, node) / "result.json"
        value = json.loads(result_path.read_bytes())["outputs"]["result"]["value"]
        assert isinstance(value, str)
        return value

    run_id = run()
    for node, expected in (
        ("first", f"{first} => first"),
        ("fallback", f"{fallback} => host-fallback"),
        ("second", f"{second} => second"),
    ):
        assert output(run_id, node) == expected
        replay = _run_cli(tmp_path, "run-node", str(store.node_dir(run_id, node)))
        assert replay.returncode == 0, replay.stdout + replay.stderr
        assert expected in replay.stdout

    _write_command(first_bin, "plynx-test-native", "updated")
    second.unlink()
    second_bin.rmdir()
    assert output(run(), "first") == f"{first} => first"
    fresh_id = run("--no-cache")
    assert output(fresh_id, "first") == f"{first} => updated"
    assert output(fresh_id, "second") == f"{host} => host"
    replay = _run_cli(tmp_path, "run-node", str(store.node_dir(run_id, "second")))
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert f"{host} => host" in replay.stdout


def _snapshot_db_bytes(workspace: Path) -> bytes:
    db_path = workspace / ".plynx" / "plynx.db"
    return db_path.read_bytes()


def test_run_node_reruns_failed_node_in_scratch_prints_traceback_and_leaves_sqlite_unchanged(
    tmp_path: Path,
) -> None:
    """plynx run-node runs a failed node in scratch, prints traceback, and leaves DB untouched."""
    ops_file = _create_debug_pack(tmp_path)
    sample_file = tmp_path / "sample.txt"
    sample_file.write_text("payload_42\n", encoding="utf-8")

    wf_path = tmp_path / "debug_wf.yaml"
    wf_path.write_text(
        """version: 1
name: debug_wf
nodes:
  boom:
    op: debug_pack/ops:BuggyOp
    inputs:
      src: sample.txt
""",
        encoding="utf-8",
    )

    run_res = _run_cli(tmp_path, "run", str(wf_path))
    assert run_res.returncode == 1

    store = RunStore(tmp_path)
    run_id = store.list_runs()[0].id
    node_dir = store.node_dir(run_id, "boom")
    events_path = store.run_dir(run_id) / "events.jsonl"
    stderr_log = store.run_dir(run_id) / "logs" / "boom.stderr.log"

    # Snapshot SQLite state, DB bytes, event log, and node directory contents before run-node.
    state_before = store.get_run_state(run_id)
    assert state_before is not None
    assert state_before.status == RunStatus.FAILED
    assert state_before.nodes["boom"].status == NodeStatus.FAILED
    assert state_before.nodes["boom"].attempt == 1
    db_sha_before = hashlib.sha256(_snapshot_db_bytes(tmp_path)).hexdigest()
    events_before = events_path.read_bytes()
    stderr_log_before = stderr_log.read_bytes()
    workdir_before = sorted(p.name for p in (node_dir / "workdir").iterdir())

    # 1. Re-run the failed node via `plynx run-node <node_dir>`: streams output & traceback.
    debug_fail = _run_cli(tmp_path, "run-node", str(node_dir))
    assert debug_fail.returncode == 1
    assert "debug stdout: content=payload_42" in debug_fail.stdout
    assert "Traceback (most recent call last):" in debug_fail.stderr
    assert "ValueError: boom on payload_42" in debug_fail.stderr

    # Verify SQLite, events.jsonl, logs, and original node_dir are completely untouched.
    assert hashlib.sha256(_snapshot_db_bytes(tmp_path)).hexdigest() == db_sha_before
    assert events_path.read_bytes() == events_before
    assert stderr_log.read_bytes() == stderr_log_before
    assert sorted(p.name for p in (node_dir / "workdir").iterdir()) == workdir_before
    assert store.get_run_state(run_id) == state_before

    # 2. Fix the op source so it writes a scratch artifact and succeeds; re-run with run-node.
    ops_file.write_text(
        """from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op


class BuggyOp(Op):
    \"\"\"Reads a file input, writes to scratch workdir, and succeeds.\"\"\"

    TITLE = "Buggy op"
    CACHEABLE = False

    class Outputs(TypedDict):
        text: str

    def run(self, src: Path) -> Outputs:
        content = src.read_text(encoding="utf-8").strip()
        Path("scratch_only.txt").write_text("ephemeral", encoding="utf-8")
        print(f"fixed stdout: {content}", flush=True)
        return {"text": f"ok:{content}"}
""",
        encoding="utf-8",
    )

    debug_ok = _run_cli(tmp_path, "run-node", str(node_dir))
    assert debug_ok.returncode == 0, f"stdout={debug_ok.stdout}\nstderr={debug_ok.stderr}"
    assert "fixed stdout: payload_42" in debug_ok.stdout

    # Original node workdir must NOT have scratch_only.txt, outputs.json, or DB changes.
    assert not (node_dir / "workdir" / "scratch_only.txt").exists()
    assert not (node_dir / "outputs.json").exists()
    assert hashlib.sha256(_snapshot_db_bytes(tmp_path)).hexdigest() == db_sha_before
    assert store.get_run_state(run_id) == state_before


def test_run_node_missing_dir_or_inputs_exits_1(tmp_path: Path) -> None:
    """plynx run-node exits 1 cleanly if directory or inputs.json is missing."""
    missing = _run_cli(tmp_path, "run-node", str(tmp_path / "does_not_exist"))
    assert missing.returncode == 1
    assert "not found" in missing.stderr

    empty_dir = tmp_path / "empty_node"
    empty_dir.mkdir()
    no_inputs = _run_cli(tmp_path, "run-node", str(empty_dir))
    assert no_inputs.returncode == 1
    assert "inputs.json" in no_inputs.stderr


def test_run_node_blocks_write_side_effects_unless_flag_passed_and_allows_read(
    tmp_path: Path,
) -> None:
    """plynx run-node blocks SideEffect.WRITE without --allow-side-effects, and allows READ."""
    ops_file = _create_debug_pack(tmp_path)
    marker_file = (tmp_path / "external_mutation.log").as_posix()
    ops_file.write_text(
        f"""from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op, SideEffect


class LiveReadOp(Op):
    TITLE = "Live Read"
    CACHEABLE = False
    SIDE_EFFECTS = SideEffect.READ

    class Outputs(TypedDict):
        data: str

    def run(self, query: str) -> Outputs:
        print(f"read query={{query}}", flush=True)
        return {{"data": query}}


class ExternalWriteOp(Op):
    TITLE = "External Write"
    SIDE_EFFECTS = SideEffect.WRITE

    class Outputs(TypedDict):
        sent: bool

    def run(self, msg: str) -> Outputs:
        with open({marker_file!r}, "a", encoding="utf-8") as fh:
            fh.write(msg + "\\n")
        print(f"wrote msg={{msg}}", flush=True)
        return {{"sent": True}}
""",
        encoding="utf-8",
    )

    node_dir = tmp_path / "scratch_target"
    (node_dir / "workdir").mkdir(parents=True)
    (node_dir / "inputs.json").write_text(
        '{"schema": 1, "inputs": {"msg": {"kind": "scalar", "value": "hello-client"}}, "checkpoint_answers": {}}\n',
        encoding="utf-8",
    )

    # 1. SideEffect.WRITE without --allow-side-effects -> blocked with exit 1, zero child execution
    blocked = _run_cli(
        tmp_path,
        "run-node",
        str(node_dir),
        "--op",
        "debug_pack/ops:ExternalWriteOp",
    )
    assert blocked.returncode == 1
    assert "side_effects='write'" in blocked.stderr
    assert "--allow-side-effects" in blocked.stderr
    assert not Path(marker_file).exists()

    # 2. SideEffect.WRITE with --allow-side-effects -> executes in scratch
    allowed = _run_cli(
        tmp_path,
        "run-node",
        str(node_dir),
        "--op",
        "debug_pack/ops:ExternalWriteOp",
        "--allow-side-effects",
    )
    assert allowed.returncode == 0, f"stdout={allowed.stdout}\nstderr={allowed.stderr}"
    assert "wrote msg=hello-client" in allowed.stdout
    assert Path(marker_file).read_text(encoding="utf-8") == "hello-client\n"

    # 3. SideEffect.READ runs without --allow-side-effects
    read_dir = tmp_path / "read_target"
    (read_dir / "workdir").mkdir(parents=True)
    (read_dir / "inputs.json").write_text(
        '{"schema": 1, "inputs": {"query": {"kind": "scalar", "value": "PROJ-123"}}, "checkpoint_answers": {}}\n',
        encoding="utf-8",
    )
    read_res = _run_cli(
        tmp_path,
        "run-node",
        str(read_dir),
        "--op",
        "debug_pack/ops:LiveReadOp",
    )
    assert read_res.returncode == 0, f"stdout={read_res.stdout}\nstderr={read_res.stderr}"
    assert "read query=PROJ-123" in read_res.stdout
