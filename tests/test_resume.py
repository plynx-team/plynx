"""Tests for Task 4.4: plynx resume for failed and waiting runs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from plynx.api_models import (
    CheckpointResolvedEvent,
    NodeStatus,
    RunStatus,
    StageGateStatus,
    StageResolvedEvent,
)
from plynx.store import RunOwnershipError, RunStore, StoreError
from plynx_sdk.protocol import ResultManifest, ScalarValue

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_WORKFLOW = ROOT / "examples" / "workflows" / "foo_or_woo.yaml"
SDK_PATH = ROOT / "packages" / "plynx-sdk"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("CI", None)
    return env


def _run_cli(
    cwd: Path,
    *args: str,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "plynx.cli", *args],
        cwd=cwd,
        input=stdin_text,
        capture_output=True,
        text=True,
        env=_clean_env(),
        check=False,
    )


def _create_resume_pack(workspace: Path, counter_file: Path) -> Path:
    pack_dir = workspace / "custom_packs" / "resume_pack"
    src_dir = pack_dir / "src" / "resume_pack"
    src_dir.mkdir(parents=True)
    sdk_posix = SDK_PATH.resolve().as_posix()
    (pack_dir / "pyproject.toml").write_text(
        f"""[project]
name = "resume-pack"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[tool.uv.sources]
plynx-sdk = {{ path = "{sdk_posix}", editable = true }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/resume_pack"]
""",
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    ops_file = src_dir / "ops.py"
    counter_posix = counter_file.resolve().as_posix()
    ops_file.write_text(
        f"""from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op


class Stamp(Op):
    \"\"\"Non-cacheable op that logs every execution to a counter file.\"\"\"

    TITLE = "Stamp"
    CACHEABLE = False

    class Outputs(TypedDict):
        value: str

    def run(self, tag: str) -> Outputs:
        counter = Path("{counter_posix}")
        with counter.open("a", encoding="utf-8") as handle:
            handle.write(f"{{tag}}\\n")
        return {{"value": f"{{tag}}_v1"}}


class Flaky(Op):
    \"\"\"Op that initially fails until its source is fixed.\"\"\"

    TITLE = "Flaky"
    CACHEABLE = False

    class Outputs(TypedDict):
        out: str

    def run(self, text: str) -> Outputs:
        raise RuntimeError("intentional initial failure")
""",
        encoding="utf-8",
    )
    return ops_file


def test_fix_failing_node_source_and_resume_runs_only_failed_and_dependents(
    tmp_path: Path,
) -> None:
    """Fix a failing node's source, resume: only that node and its dependents run."""
    counter_file = tmp_path / "exec_log.txt"
    ops_file = _create_resume_pack(tmp_path, counter_file)
    wf_path = tmp_path / "pipeline.yaml"
    wf_path.write_text(
        """version: 1
name: resume_pipeline
nodes:
  upstream:
    op: resume_pack/ops:Stamp
    inputs:
      tag: up
  side:
    op: resume_pack/ops:Stamp
    inputs:
      tag: side
  flaky:
    op: resume_pack/ops:Flaky
    inputs:
      text: $upstream.value
  downstream:
    op: standard_io/text:Concat
    inputs:
      a: $flaky.out
      b: $side.value
""",
        encoding="utf-8",
    )

    first = _run_cli(tmp_path, "run", str(wf_path))
    assert first.returncode == 1, f"stdout={first.stdout}\nstderr={first.stderr}"

    store = RunStore(tmp_path)
    runs = store.list_runs()
    assert len(runs) == 1
    run_id = runs[0].id
    failed_state = store.get_run_state(run_id)
    assert failed_state is not None
    assert failed_state.status == RunStatus.FAILED
    assert failed_state.nodes["upstream"].status == NodeStatus.SUCCESS
    assert failed_state.nodes["side"].status == NodeStatus.SUCCESS
    assert failed_state.nodes["flaky"].status == NodeStatus.FAILED
    assert failed_state.nodes["flaky"].attempt == 1
    assert failed_state.nodes["downstream"].status == NodeStatus.BLOCKED
    assert failed_state.nodes["downstream"].attempt == 0
    assert failed_state.owner_pid is None

    exec_lines_before = sorted(counter_file.read_text(encoding="utf-8").splitlines())
    assert exec_lines_before == ["side", "up"]

    # Fix the failing node's source file.
    fixed_src = ops_file.read_text(encoding="utf-8").replace(
        'raise RuntimeError("intentional initial failure")',
        'return {"out": text + "_fixed:"}',
    )
    ops_file.write_text(fixed_src, encoding="utf-8")

    # Resume using the run_id (in a fresh CLI subprocess that takes ownership).
    resumed = _run_cli(tmp_path, "resume", run_id)
    assert resumed.returncode == 0, f"stdout={resumed.stdout}\nstderr={resumed.stderr}"

    # Non-cacheable completed nodes ('upstream' and 'side') MUST NOT have re-run.
    exec_lines_after = sorted(counter_file.read_text(encoding="utf-8").splitlines())
    assert exec_lines_after == ["side", "up"]

    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.error is None
    assert final_state.owner_pid is None
    assert final_state.nodes["upstream"].attempt == 1
    assert final_state.nodes["side"].attempt == 1
    assert final_state.nodes["flaky"].attempt == 2
    assert final_state.nodes["flaky"].status == NodeStatus.SUCCESS
    assert final_state.nodes["downstream"].attempt == 1
    assert final_state.nodes["downstream"].status == NodeStatus.SUCCESS

    downstream_res = ResultManifest.from_json(
        (store.node_dir(run_id, "downstream") / "result.json").read_text(encoding="utf-8")
    )
    assert downstream_res.outputs["text"] == ScalarValue(value="up_v1_fixed:side_v1")

    stderr_log = (store.run_dir(run_id) / "logs" / "flaky.stderr.log").read_text(encoding="utf-8")
    assert "--- attempt 2 ---" in stderr_log


def test_resume_waiting_checkpoint_run_with_answer_and_interactive(tmp_path: Path) -> None:
    """plynx resume continues a paused checkpoint run via --answer or piped stdin."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_path = wf_dir / "foo_or_woo.yaml"
    shutil.copy(EXAMPLE_WORKFLOW, wf_path)

    # 1. Pause non-interactively, then resume with --answer.
    paused = _run_cli(tmp_path, "run", "--non-interactive", str(wf_path))
    assert paused.returncode == 2
    store = RunStore(tmp_path)
    run_id = store.list_runs()[0].id
    paused_state = store.get_run_state(run_id)
    assert paused_state is not None
    assert paused_state.status == RunStatus.WAITING_FOR_USER
    assert paused_state.owner_pid is None

    resumed = _run_cli(tmp_path, "resume", run_id, "--answer", "pick.cp_0=woo")
    assert resumed.returncode == 0, f"stdout={resumed.stdout}\nstderr={resumed.stderr}"

    done_state = store.get_run_state(run_id)
    assert done_state is not None
    assert done_state.status == RunStatus.SUCCESS
    assert done_state.nodes["pick"].attempt == 2
    assert done_state.nodes["echo"].status == NodeStatus.SUCCESS

    echo_res = ResultManifest.from_json(
        (store.node_dir(run_id, "echo") / "result.json").read_text(encoding="utf-8")
    )
    assert echo_res.outputs["text"] == ScalarValue(value="woo")

    events = store.event_log(run_id).read_after(0)
    assert len([e for e in events if isinstance(e, CheckpointResolvedEvent)]) == 1

    # 2. Pause non-interactively, then resume interactively with piped stdin.
    paused_2 = _run_cli(tmp_path, "run", "--non-interactive", str(wf_path))
    assert paused_2.returncode == 2
    run_id_2 = next(r.id for r in store.list_runs() if r.id != run_id)

    resumed_2 = _run_cli(tmp_path, "resume", run_id_2, stdin_text="1\n")
    assert resumed_2.returncode == 0, f"stdout={resumed_2.stdout}\nstderr={resumed_2.stderr}"
    echo_res_2 = ResultManifest.from_json(
        (store.node_dir(run_id_2, "echo") / "result.json").read_text(encoding="utf-8")
    )
    assert echo_res_2.outputs["text"] == ScalarValue(value="foo")


def test_resume_waiting_stage_gate_does_not_rerun_stage1(tmp_path: Path) -> None:
    """Resuming a run paused at a stage gate keeps stage 1 outputs and approves to run stage 2."""
    wf_path = tmp_path / "gated.yaml"
    wf_path.write_text(
        """version: 1
name: resume_gated
stages:
  s1:
    title: "Stage 1"
    require_approval: true
  s2:
    title: "Stage 2"
nodes:
  first:
    op: standard_io/demo:Echo
    stage: s1
    inputs:
      text: stage1_done
  second:
    op: standard_io/text:Concat
    stage: s2
    inputs:
      a: $first.text
      b: _stage2
""",
        encoding="utf-8",
    )

    paused = _run_cli(tmp_path, "run", "--non-interactive", "--no-cache", str(wf_path))
    assert paused.returncode == 2

    store = RunStore(tmp_path)
    run_id = store.list_runs()[0].id
    resumed = _run_cli(tmp_path, "resume", run_id, stdin_text="y\n")
    assert resumed.returncode == 0, f"stdout={resumed.stdout}\nstderr={resumed.stderr}"

    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.nodes["first"].attempt == 1
    assert final_state.nodes["second"].attempt == 1
    assert final_state.stage_gates["s1"].status == StageGateStatus.APPROVED

    events = store.event_log(run_id).read_after(0)
    assert len([e for e in events if isinstance(e, StageResolvedEvent)]) == 1


def test_claim_run_rejects_live_other_owner_and_succeeded_run(tmp_path: Path) -> None:
    """claim_run_for_resume refuses runs owned by another live process or already SUCCESS."""
    store = RunStore(tmp_path)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        running_id = store.create_run(
            workflow_path="wf.yaml",
            workflow_bytes=b"version: 1\n",
            node_ids=["a"],
            owner_pid=sleeper.pid,
            status=RunStatus.RUNNING,
        )
        with pytest.raises(RunOwnershipError):
            store.claim_run(running_id, "resume")
    finally:
        sleeper.kill()
        sleeper.wait()

    done_id = store.create_run(
        workflow_path="wf.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=["a"],
        status=RunStatus.SUCCESS,
    )
    with pytest.raises(StoreError):
        store.claim_run(done_id, "resume")


def test_resume_non_interactive_stage_input_gate_with_set_and_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """plynx resume --non-interactive resolves a waiting INPUT gate via --set and --input."""
    from click.testing import CliRunner
    from plynx.cli import main as cli_main

    (tmp_path / ".plynx").mkdir()
    monkeypatch.chdir(tmp_path)

    sample_file = tmp_path / "doc.txt"
    sample_file.write_text("file_payload", encoding="utf-8")

    wf_path = tmp_path / "stage_inputs.yaml"
    wf_path.write_text(
        """version: 1
name: stage_inputs
stages:
  s1:
    title: "1. Prep"
  s2:
    title: "2. Consume"
nodes:
  prep:
    op: standard_io/demo:Echo
    stage: s1
    inputs:
      text: "ready:"
  tag:
    op: standard_io/demo:Echo
    stage: s2
  read_doc:
    op: standard_io/demo:ReadText
    stage: s2
  join:
    op: standard_io/text:Concat
    stage: s2
    inputs:
      a: $read_doc.text
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    paused = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_path)])
    assert paused.exit_code == 2, paused.output

    store = RunStore(tmp_path)
    run_id = store.list_runs()[0].id
    mid_state = store.get_run_state(run_id)
    assert mid_state is not None
    assert mid_state.status == RunStatus.WAITING_FOR_USER
    assert mid_state.stage_gates["s2"].status == StageGateStatus.WAITING

    # Resuming without supplying required inputs stays WAITING_FOR_USER (exit 2)
    still_paused = runner.invoke(cli_main, ["resume", run_id, "--non-interactive"])
    assert still_paused.exit_code == 2

    gate_id = mid_state.stage_gates["s2"].occurrence_id
    for key in ("unknown.text", "tag.typo"):
        invalid = runner.invoke(
            cli_main, ["resume", run_id, "--non-interactive", "--set", f"{key}=oops"]
        )
        assert invalid.exit_code == 1 and key in invalid.stderr
    partial = runner.invoke(
        cli_main, ["resume", run_id, "--non-interactive", "--set", "tag.text=007"]
    )
    assert partial.exit_code == 2, partial.output
    pending = store.get_run_state(run_id)
    assert pending and pending.run_inputs["tag.text"] == "007"
    assert pending.input_sources["tag.text"] == "cli"
    assert pending.stage_gates["s2"].occurrence_id == gate_id
    assert pending.stage_gates["s2"].status == StageGateStatus.WAITING

    # Resuming with nonexistent file path fails validation (exit 1)
    bad_file = runner.invoke(
        cli_main,
        ["resume", run_id, "--non-interactive", "--input", "read_doc.path=missing.txt"],
    )
    assert bad_file.exit_code == 1
    assert "missing.txt" in bad_file.stderr or "Expected an existing file path" in bad_file.stderr

    # Supplying --input and --set approves the INPUT gate and completes the run (exit 0)
    resumed = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--input",
            "read_doc.path=doc.txt",
            "--set",
            "join.b=_suffix",
        ],
    )
    assert resumed.exit_code == 0, resumed.output

    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.stage_gates["s2"].status == StageGateStatus.APPROVED
    assert final_state.run_inputs["read_doc.path"] == "doc.txt"
    assert final_state.run_inputs["join.b"] == "_suffix"
    assert final_state.input_sources["join.b"] == "cli"
    decision = next(d for d in final_state.decisions if d.occurrence_id == gate_id)
    assert decision.outcome == "answered" and decision.source == "cli"
    manifest = json.loads((store.run_dir(run_id) / "run_manifest.json").read_text())
    assert manifest["run_inputs"] == final_state.run_inputs
    assert manifest["input_sources"] == final_state.input_sources
    join_res = ResultManifest.from_json(
        (store.node_dir(run_id, "join") / "result.json").read_text(encoding="utf-8")
    )
    assert join_res.outputs["text"] == ScalarValue(value="file_payload_suffix")


def test_resume_non_interactive_approve_stage_before_write_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """plynx resume --non-interactive --approve-stage unblocks a pre-write stage gate."""
    from click.testing import CliRunner
    from plynx.cli import main as cli_main

    (tmp_path / ".plynx").mkdir()
    monkeypatch.chdir(tmp_path)

    marker_file = tmp_path / "external_write.log"
    pack_dir = tmp_path / "custom_packs" / "write_pack"
    src_dir = pack_dir / "src" / "write_pack"
    src_dir.mkdir(parents=True)
    sdk_posix = SDK_PATH.resolve().as_posix()
    (pack_dir / "pyproject.toml").write_text(
        f"""[project]
name = "write-pack"
version = "0.1.0"
description = "Synthetic pack with a SideEffect.WRITE operation for resume tests."
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[tool.uv.sources]
plynx-sdk = {{ path = "{sdk_posix}", editable = true }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/write_pack"]
""",
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        f"""from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op, SideEffect

class PublishPayload(Op):
    \"\"\"Record an external write payload.\"\"\"
    TITLE = "Publish Payload"
    SIDE_EFFECTS = SideEffect.WRITE
    CACHEABLE = False

    class Outputs(TypedDict):
        ack: str

    def run(self, body: str) -> Outputs:
        Path("{marker_file.as_posix()}").write_text(body, encoding="utf-8")
        return {{"ack": "sent:" + body}}
""",
        encoding="utf-8",
    )

    wf_path = tmp_path / "write_flow.yaml"
    wf_path.write_text(
        """version: 1
name: write_flow
stages:
  review:
    title: "1. Review"
    require_approval: true
  deliver:
    title: "2. Deliver"
nodes:
  draft:
    op: standard_io/demo:Echo
    stage: review
    inputs:
      text: "approved_message"
  publish:
    op: write_pack/ops:PublishPayload
    stage: deliver
    inputs:
      body: $draft.text
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    paused = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_path)])
    assert paused.exit_code == 2, paused.output
    assert not marker_file.exists()

    store = RunStore(tmp_path)
    run_id = store.list_runs()[0].id

    # Approving a stage with no open gate errors with exit 1
    bad_stage = runner.invoke(
        cli_main, ["resume", run_id, "--non-interactive", "--approve-stage", "deliver"]
    )
    assert bad_stage.exit_code == 1
    assert "no waiting stage approval gate" in bad_stage.stderr
    assert not marker_file.exists()

    gate = store.get_stage_gate(run_id, "review")
    assert gate is not None
    flags = ["resume", run_id, "--non-interactive", "--approve-stage", "review"]
    # The owner can observe a gate resolution immediately, even when another CLI cannot resume.
    claim = store.claim_run(run_id, "resume")
    busy = _run_cli(tmp_path, *flags)
    assert busy.returncode == 1 and "owned by live process" in busy.stderr
    assert store.get_stage_gate(run_id, "review") == gate
    store.update_run_status(run_id, RunStatus.WAITING_FOR_USER)
    store.release_ownership(run_id, claim)

    snapshot = store.run_dir(run_id) / "workflow.snapshot.yaml"
    original = snapshot.read_bytes()
    snapshot.write_bytes(original.replace(b"approved_message", b"modified_message"))
    invalid = runner.invoke(cli_main, flags)
    assert invalid.exit_code == 1 and "mutation" in invalid.stderr
    assert store.get_stage_gate(run_id, "review") == gate
    snapshot.write_bytes(original)

    # Approving the waiting stage gate runs the write op and exits 0
    approved = runner.invoke(
        cli_main, ["resume", run_id, "--non-interactive", "--approve-stage", "review"]
    )
    assert approved.exit_code == 0, approved.output
    assert marker_file.read_text(encoding="utf-8") == "approved_message"
    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.stage_gates["review"].status == StageGateStatus.APPROVED
    assert final_state.stage_gates["review"].occurrence_id == gate.occurrence_id
    closed = runner.invoke(cli_main, flags)
    assert closed.exit_code == 1 and "no waiting stage approval gate" in closed.stderr


def test_resume_non_interactive_approve_and_reject_patch_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """plynx resume --non-interactive --approve-patch and --reject-patch resolve validator patches."""
    import json

    from click.testing import CliRunner
    from plynx.cli import main as cli_main
    from plynx.workflow.models import stage_validator_node_id

    (tmp_path / ".plynx").mkdir()
    (tmp_path / "workflows").mkdir()
    monkeypatch.chdir(tmp_path)

    pack_dir = tmp_path / "custom_packs" / "patch_pack"
    src_dir = pack_dir / "src" / "patch_pack"
    src_dir.mkdir(parents=True)
    sdk_posix = SDK_PATH.resolve().as_posix()
    (pack_dir / "pyproject.toml").write_text(
        f"""[project]
name = "patch-pack"
version = "0.1.0"
description = "Synthetic pack for resume --approve-patch and --reject-patch tests."
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[tool.uv.sources]
plynx-sdk = {{ path = "{sdk_posix}", editable = true }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/patch_pack"]
""",
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        """from typing import TypedDict
from plynx_sdk import Op

class WarnIngest(Op):
    \"\"\"Emit a warning with input text.\"\"\"
    TITLE = "Warn Ingest"

    class Outputs(TypedDict):
        text: str

    def run(self, text: str) -> Outputs:
        self.warn("Needs normalization")
        return {"text": text}
""",
        encoding="utf-8",
    )

    val_nid = stage_validator_node_id("s1")
    mock_file = tmp_path / "mock_sup.json"
    mock_file.write_text(
        json.dumps(
            {
                val_nid: {
                    "status": "propose_patch",
                    "session_id": "sess_patch",
                    "graph_patch": {
                        "reason": "**Normalize text** before finishing.",
                        "add_nodes": {
                            "norm": {
                                "op": "standard_io/text:Concat",
                                "stage": "s1",
                                "inputs": {"a": "$ingest.text", "b": "_normalized"},
                            }
                        },
                        "rewire_inputs": {"finish": {"text": "$norm.text"}},
                    },
                    "outputs": {"summary": "Proposed normalization splice."},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_file))

    wf_file = tmp_path / "workflows" / "patch_flow.yaml"
    wf_file.write_text(
        """version: 1
name: patch_flow
stages:
  s1:
    title: "1. Ingest"
    validator:
      op: standard_io/agent:StageSupervisor
      mode: on_anomaly
      allow_graph_edits: confirm
      inputs:
        provider: mock
  s2:
    title: "2. Finish"
nodes:
  ingest:
    op: patch_pack/ops:WarnIngest
    stage: s1
    inputs:
      text: "raw"
  finish:
    op: standard_io/demo:Echo
    stage: s2
    inputs:
      text: $ingest.text
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    store = RunStore(tmp_path)

    # Run 1: pause -> conflict check -> --approve-patch s1
    r1 = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r1.exit_code == 2, r1.output
    run_id_1 = store.list_runs(limit=1)[0].id

    conflict = runner.invoke(
        cli_main,
        ["resume", run_id_1, "--non-interactive", "--approve-patch", "s1", "--reject-patch", "s1"],
    )
    assert conflict.exit_code == 1
    assert "cannot be passed to both" in conflict.stderr

    missing_patch = runner.invoke(
        cli_main,
        ["resume", run_id_1, "--non-interactive", "--approve-patch", "s2"],
    )
    assert missing_patch.exit_code == 1
    assert "no open graph patch confirmation checkpoint" in missing_patch.stderr

    state = store.get_run_state(run_id_1)
    assert state is not None
    cp = next(cp for cp in state.checkpoints if cp.graph_patch is not None)
    contradictory = runner.invoke(
        cli_main,
        [
            "resume",
            run_id_1,
            "--non-interactive",
            "--approve-patch",
            "s1",
            "--answer",
            f"{cp.node_id}.{cp.checkpoint_id}=Reject",
        ],
    )
    assert contradictory.exit_code == 1 and "Conflicting answers" in contradictory.stderr
    approved = runner.invoke(
        cli_main, ["resume", run_id_1, "--non-interactive", "--approve-patch", "s1"]
    )
    assert approved.exit_code == 0, approved.output
    st1 = store.get_run_state(run_id_1)
    assert st1 is not None and st1.status == RunStatus.SUCCESS
    assert "norm" in st1.nodes and st1.nodes["norm"].status == NodeStatus.SUCCESS
    finish_1 = ResultManifest.from_json(
        (store.node_dir(run_id_1, "finish") / "result.json").read_text(encoding="utf-8")
    )
    assert finish_1.outputs["text"] == ScalarValue(value="raw_normalized")

    closed = runner.invoke(
        cli_main, ["resume", run_id_1, "--non-interactive", "--reject-patch", "s1"]
    )
    assert closed.exit_code == 1 and "no open graph patch" in closed.stderr

    # Run 2: pause -> --ignore-patch s1 continues without applying the patch
    r2 = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r2.exit_code == 2, r2.output
    run_id_2 = next(r.id for r in store.list_runs(limit=2) if r.id != run_id_1)

    ignored = runner.invoke(
        cli_main, ["resume", run_id_2, "--non-interactive", "--ignore-patch", "s1"]
    )
    assert ignored.exit_code == 0, ignored.output
    st2 = store.get_run_state(run_id_2)
    assert st2 is not None and st2.status == RunStatus.SUCCESS
    assert "norm" not in st2.nodes
    assert (store.node_dir(run_id_2, val_nid) / "graph_patch.ignored.json").is_file()
    finish_2 = ResultManifest.from_json(
        (store.node_dir(run_id_2, "finish") / "result.json").read_text(encoding="utf-8")
    )
    assert finish_2.outputs["text"] == ScalarValue(value="raw")

    # Run 3: pause -> --reject-patch s1 fails the validator, blocks downstream, and fails the run
    r3 = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r3.exit_code == 2, r3.output
    run_id_3 = next(r.id for r in store.list_runs(limit=3) if r.id not in (run_id_1, run_id_2))

    conflict_ignore = runner.invoke(
        cli_main,
        ["resume", run_id_3, "--non-interactive", "--ignore-patch", "s1", "--reject-patch", "s1"],
    )
    assert conflict_ignore.exit_code == 1
    assert "cannot be passed to both" in conflict_ignore.stderr

    rejected = runner.invoke(
        cli_main, ["resume", run_id_3, "--non-interactive", "--reject-patch", "s1"]
    )
    assert rejected.exit_code == 1, rejected.output
    st3 = store.get_run_state(run_id_3)
    assert st3 is not None and st3.status == RunStatus.FAILED
    assert "norm" not in st3.nodes
    assert st3.nodes[val_nid].status == NodeStatus.FAILED
    assert st3.nodes["finish"].status == NodeStatus.BLOCKED
    assert (store.node_dir(run_id_3, val_nid) / "graph_patch.rejected.json").is_file()


def test_cli_reset_changes_answer_and_reuses_unchanged_consumer(tmp_path: Path) -> None:
    (tmp_path / "plynx.yaml").touch()
    flow = tmp_path / "workflow.yaml"
    flow.write_text(
        """nodes:
  pick: {op: 'standard_io/interactive:AskChoice', inputs: {options_csv: 'amber,indigo'}}
  file: {op: 'standard_io/demo:WriteText', inputs: {text: $pick.choice}}
  root: {op: 'standard_io/demo:Echo', inputs: {text: same}}
  consumer: {op: 'standard_io/demo:WriteText', inputs: {text: $root.text}}
  keep: {op: 'standard_io/demo:Echo', inputs: {text: independent}}
""",
        encoding="utf-8",
    )
    first = _run_cli(tmp_path, "run", str(flow), "--non-interactive")
    assert first.returncode == 2, first.stderr
    store = RunStore(tmp_path)
    (run,) = store.list_runs()
    rid = run.id
    resume = ("resume", rid, "--non-interactive")
    answered = _run_cli(tmp_path, *resume, "--answer", "pick.cp_0=amber")
    assert answered.returncode == 0, answered.stderr
    before = store.get_run_state(rid)
    assert before and before.status == RunStatus.SUCCESS
    reset = _run_cli(tmp_path, "reset", rid, "pick", "root", stdin_text="y\n")
    assert reset.returncode == 0, reset.stderr
    paused = _run_cli(tmp_path, *resume)
    assert paused.returncode == 2, paused.stderr
    resumed = _run_cli(tmp_path, *resume, "--answer", "pick.cp_0=indigo")
    assert resumed.returncode == 0, resumed.stderr
    state = store.get_run_state(rid)
    assert state and state.id == before.id and state.status == RunStatus.SUCCESS
    assert state.nodes["keep"] == before.nodes["keep"]
    assert state.nodes["root"].attempt == 1 and not state.nodes["root"].cache_hit
    assert state.nodes["consumer"].attempt == 0 and state.nodes["consumer"].cache_hit
    old, receipt, new = state.decisions
    assert (old.kind, old.outcome, old.answer) == ("checkpoint", "superseded", "amber")
    assert (new.kind, new.outcome, new.answer) == ("checkpoint", "answered", "indigo")
    assert old.occurrence_id != new.occurrence_id
    assert receipt.kind == "node_reset" and receipt.occurrence_id in reset.stdout
    directory = store.node_dir(rid, "file")
    archive = directory / "attempts" / receipt.occurrence_id
    assert (archive / "workdir" / "out.txt").read_bytes() == b"amber"
    assert (directory / "workdir" / "out.txt").read_bytes() == b"indigo"
