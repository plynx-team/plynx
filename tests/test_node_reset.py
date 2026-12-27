"""Durable node reset, process death, and occurrence-scoped replay."""

import asyncio
import json
import multiprocessing
import os
import sqlite3
from pathlib import Path
from typing import Any, Never

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from plynx.api_models import NodeRunState, NodeStatus, RunStatus, StageGateKind
from plynx.cas.blob_store import BlobStore
from plynx.cli import main
from plynx.engine import Scheduler, SchedulerOptions
from plynx.engine.reset import apply_reset, plan_reset
from plynx.registry import PackRegistry
from plynx.server import create_app
from plynx.store import RunOwnershipError, RunStore
from plynx.store.node_reset import JOURNAL, ResetApplication
from plynx.store.recorded_ports import recorded_ports
from plynx.workflow.models import parse_workflow_yaml, stage_validator_node_id
from plynx.workflow.validator import get_stage_fields
from plynx_sdk.protocol import InputsManifest, ResultManifest, ScalarValue

from tests.fakes.fake_executor import FakeExecutor, FakeNodeScript

FLOW = b"""
stages:
  prepare:
    inputs: [{ref: $ask.question}, {ref: $sibling.b}]
    require_approval: true
  finish: {}
nodes:
  ask: {op: 'standard_io/interactive:AskChoice', stage: prepare}
  sibling: {op: 'standard_io/text:Concat', stage: prepare, inputs: {a: independent}}
  echo: {op: 'standard_io/demo:Echo', stage: finish, inputs: {text: $ask.choice}}
"""


def _completed(store: RunStore, registry: PackRegistry) -> str:
    fields = get_stage_fields(parse_workflow_yaml(FLOW), registry)[0]
    rid = store.create_run(
        workflow_path="workflow.yaml",
        workflow_bytes=FLOW,
        node_ids=["ask", "echo", "sibling"],
        run_inputs={"ask.question": "Pick one", "sibling.b": "!"},
        input_sources={"ask.question": "stage", "sibling.b": "stage"},
        reviewed_stage=fields,
        occurrence_id="launch",
        launch_hash="original",
    )
    store.create_checkpoint(rid, "ask", "cp_0", "Pick one", options=["foo", "woo"])
    assert store.answer_checkpoint(rid, "ask", "cp_0", "foo", answered_at=10)
    gate = store.create_stage_gate(rid, "prepare")
    assert store.approve_stage_gate(
        rid, "prepare", kind=gate.kind, occurrence_id=gate.occurrence_id
    )
    for nid in ("ask", "echo", "sibling"):
        directory = store.node_dir(rid, nid)
        result = ResultManifest(
            status="SUCCESS",
            cache_key="prior-key",
            cache_hit=False,
            started_at=1,
            finished_at=2,
            outputs={"choice" if nid == "ask" else "text": ScalarValue(value="foo")},
        )
        (directory / "result.json").write_text(result.to_json(), encoding="utf-8")
        (directory / "outputs.json").write_text("{}", encoding="utf-8")
        (directory / "inputs.json").write_text(
            InputsManifest(inputs={}, checkpoint_answers={"cp_0": "foo"}).to_json(),
            encoding="utf-8",
        )
        (directory / "workdir" / "provider-session").write_text("prior", encoding="utf-8")
        store.update_node_status(
            rid,
            nid,
            NodeStatus.SUCCESS,
            attempt=1,
            cache_key="prior-key",
            cache_hit=True,
            warnings=["prior"],
            started_at=1,
            finished_at=2,
            exit_code=0,
        )
    for filename in (
        "agent_turns.json",
        "repair_replay.json",
        "graph_patch.json",
        "checkpoint.json",
    ):
        (store.node_dir(rid, "ask") / filename).write_bytes(b'{"session_id":"old"}')
    store.update_run_status(rid, RunStatus.SUCCESS, finished_at=3)
    return rid


def _files(directory: Path) -> dict[Path, bytes]:
    return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def _crash_reset(workspace: Path, rid: str, reset_id: str, boundary: str) -> None:
    store = RunStore(workspace)

    def die(*_: Any) -> Never:
        os._exit(76)

    def move_and_die(src: Path, dst: Path) -> Never:
        os.rename(src, dst)
        die()

    with pytest.MonkeyPatch.context() as patch:
        if boundary == "first_move":
            patch.setattr(Path, "rename", move_and_die)
        elif boundary == "all_moves":
            patch.setattr(ResetApplication, "commit_state", die)
        else:
            patch.setattr(store, "_write_manifest_inputs", die)
        apply_reset(store, PackRegistry(workspace), rid, ["ask"], reset_id)


@pytest.mark.parametrize("boundary", ["first_move", "all_moves", "sqlite_commit"])
def test_recover_reset_after_process_death(
    tmp_path: Path, boundary: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _completed(store, registry)
    before = store.get_run_state(rid)
    assert before
    earlier = store.node_dir(rid, "ask") / "attempts" / "previous" / "result.json"
    earlier.parent.mkdir(parents=True)
    earlier.write_bytes(b"earlier")
    files = {nid: _files(store.node_dir(rid, nid)) for nid in before.nodes}
    reset_id = plan_reset(store, registry, rid, ["ask"]).plan_id
    child = multiprocessing.get_context("spawn").Process(
        target=_crash_reset, args=(tmp_path, rid, reset_id, boundary)
    )
    child.start()
    try:
        child.join(20)
        assert child.exitcode == 76
    finally:
        if child.is_alive():
            child.terminate()
            child.join()
    journal_path = store.run_dir(rid) / JOURNAL
    journal = ResetApplication.model_validate_json(journal_path.read_bytes())
    assert journal.reset_id == reset_id and set(journal.entries) == {"ask", "echo"}
    moved = sum(
        len(list((store.node_dir(rid, nid) / "attempts" / reset_id).glob("*")))
        for nid in journal.entries
    )
    expected = 1 if boundary == "first_move" else sum(map(len, journal.entries.values()))
    assert moved == expected
    assert bool(store.reset_receipt(rid, reset_id)) == (boundary == "sqlite_commit")

    reopened = RunStore(tmp_path)
    if boundary == "first_move":
        # Inspection alone must reconcile before reading active manifests.
        monkeypatch.chdir(tmp_path)
        inspected = CliRunner().invoke(main, ["runs", rid, "--json"])
        assert inspected.exit_code == 0, inspected.output
        assert json.loads(inspected.output)["status"] == "PENDING"
    elif boundary == "all_moves":
        # Explicit resume claims a formerly successful run only after recovery.
        claim = reopened.claim_run(rid, "resume")
        reopened.release_ownership(rid, claim)
    else:
        with TestClient(create_app(tmp_path)) as client:
            retry = client.post(
                f"/runs/{rid}/reset/apply", json={"roots": ["ask"], "plan_id": reset_id}
            )
            assert retry.status_code == 200, retry.text
            assert retry.json()["receipt"]["occurrence_id"] == reset_id
    receipt = apply_reset(reopened, registry, rid, ["ask"], reset_id)
    assert apply_reset(reopened, registry, rid, ["ask"], reset_id) == receipt
    assert (
        receipt.reset
        and receipt.reset.roots == ["ask"]
        and receipt.reset.affected_nodes == ["ask", "echo"]
    )
    assert receipt.reset.cleared_inputs == {"ask.question": "Pick one"}
    assert receipt.input_sources == {"ask.question": "stage"}
    assert not journal_path.exists()
    state = reopened.get_run_state(rid)
    assert state and state.id == rid and state.status == RunStatus.PENDING
    assert (
        state.owner_pid is None
        and state.finished_at is None
        and state.error is None
        and not state.cancel_requested
    )
    assert [d for d in state.decisions if d.kind == "node_reset"] == [receipt]
    assert not state.checkpoints and not state.stage_gates
    assert state.nodes["sibling"] == before.nodes["sibling"]
    assert _files(store.node_dir(rid, "sibling")) == files["sibling"]
    assert state.run_inputs == {"sibling.b": "!"} and state.input_sources == {"sibling.b": "stage"}
    manifest = json.loads((store.run_dir(rid) / "run_manifest.json").read_bytes())
    assert (manifest["run_inputs"], manifest["input_sources"]) == (
        state.run_inputs,
        state.input_sources,
    )
    assert reopened.reset_execution_state(rid) == ({"ask"}, {"prepare": {"$ask.question"}})
    assert reopened.launch_receipt("launch", "original") == rid
    assert earlier.read_bytes() == b"earlier"
    for nid in ("ask", "echo"):
        assert state.nodes[nid] == NodeRunState(node_id=nid, status=NodeStatus.PENDING)
        directory = reopened.node_dir(rid, nid)
        assert [p.name for p in directory.iterdir()] == ["attempts"]
        assert _files(directory / "attempts" / reset_id) == {
            path: data for path, data in files[nid].items() if path.parts[0] != "attempts"
        }
        assert {p.name for p in (directory / "attempts").iterdir()} == (
            {reset_id, "previous"} if nid == "ask" else {reset_id}
        )
    assert {
        p.node_id
        for p in recorded_ports(state, store.run_dir(rid), BlobStore.from_workspace(tmp_path))
    } == {"sibling"}
    with pytest.raises(RunOwnershipError):
        reopened.claim_run(rid, "auto_resume")
    old_cp = next(d for d in state.decisions if d.kind == "checkpoint")
    assert (old_cp.outcome, old_cp.answer, old_cp.decided_at) == ("superseded", "foo", 10)
    old_input = next(d for d in state.decisions if d.kind == "input")
    assert old_input.answer == before.run_inputs and old_input.input_sources == before.input_sources

    executor = FakeExecutor()
    scheduler = Scheduler(reopened, executor, registry)
    opts = SchedulerOptions(non_interactive=True)
    waiting = asyncio.run(scheduler.resume(rid, options=opts))
    gate = waiting.stage_gates["prepare"]
    assert gate.kind == StageGateKind.INPUT and gate.occurrence_id != old_input.occurrence_id
    assert [f.ref for f in gate.fields] == ["$ask.question"] and gate.fields[0].default
    assert not executor.executions
    assert not reopened.approve_stage_gate(
        rid, "prepare", kind=gate.kind, occurrence_id=old_input.occurrence_id
    )
    assert reopened.approve_stage_gate(
        rid,
        "prepare",
        kind=gate.kind,
        occurrence_id=gate.occurrence_id,
        inputs={"ask.question": "Choose again"},
        sources={"ask.question": "stage"},
    )
    waiting = asyncio.run(scheduler.resume(rid, options=opts))
    (cp,) = waiting.checkpoints
    assert (
        cp.checkpoint_id == old_cp.checkpoint_id
        and cp.occurrence_id != old_cp.occurrence_id
        and cp.answer is None
    )
    assert executor.executions[-1].inputs.checkpoint_answers == {}
    assert not reopened.answer_checkpoint(
        rid, "ask", "cp_0", "foo", occurrence_id=old_cp.occurrence_id
    )
    assert not reopened.answer_checkpoint(rid, "ask", "cp_0", "woo")
    assert reopened.answer_checkpoint(rid, "ask", "cp_0", "woo", occurrence_id=cp.occurrence_id)
    waiting = asyncio.run(scheduler.resume(rid, options=opts))
    approval = waiting.stage_gates["prepare"]
    old_approval = before.stage_gates["prepare"]
    assert (
        approval.kind == StageGateKind.APPROVAL
        and approval.occurrence_id != old_approval.occurrence_id
    )
    assert not reopened.approve_stage_gate(
        rid, "prepare", kind=approval.kind, occurrence_id=old_approval.occurrence_id
    )
    assert reopened.approve_stage_gate(
        rid, "prepare", kind=approval.kind, occurrence_id=approval.occurrence_id
    )
    done = asyncio.run(scheduler.resume(rid, options=opts))
    assert done.id == rid and done.status == RunStatus.SUCCESS
    assert done.checkpoints[0].answer == "woo"
    assert done.nodes["sibling"] == before.nodes["sibling"]
    assert reopened.reset_execution_state(rid) == (set(), {})
    assert {record.node_id for record in executor.executions} == {"ask", "echo"}
    next_id = plan_reset(reopened, registry, rid, ["ask"]).plan_id
    assert next_id != reset_id
    second = apply_reset(reopened, registry, rid, ["ask"], next_id)
    assert second.occurrence_id == next_id
    echo = store.node_dir(rid, "echo") / "attempts"
    for archived_id, answer in ((reset_id, "foo"), (next_id, "woo")):
        output = ResultManifest.from_json((echo / archived_id / "result.json").read_bytes())
        assert output.outputs["text"] == ScalarValue(value=answer)


@pytest.mark.parametrize("version", [4, 5])
def test_migrated_run_preserves_history_and_accepts_reset(tmp_path: Path, version: int) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _completed(store, registry)
    before = store.get_run_state(rid)
    with sqlite3.connect(store.db_path) as conn:
        conn.executescript("""
            UPDATE decisions SET request_json=json_remove(request_json, '$.reset');
            DROP TABLE reset_input_fields;
            ALTER TABLE node_runs DROP COLUMN bypass_cache;
        """)
        if version == 4:
            for column in ("owner_token", "owner_kind", "handoff_token", "handoff_pid"):
                conn.execute(f"ALTER TABLE runs DROP COLUMN {column}")
        conn.execute(f"PRAGMA user_version={version}")
    migrated = RunStore(tmp_path)
    assert before == migrated.get_run_state(rid)
    assert migrated.reset_execution_state(rid) == (set(), {})
    plan = plan_reset(migrated, registry, rid, ["ask"])
    apply_reset(migrated, registry, rid, ["ask"], plan.plan_id)
    assert RunStore(tmp_path).reset_execution_state(rid) == (
        {"ask"},
        {"prepare": {"$ask.question"}},
    )


@pytest.mark.parametrize("mixed", [True, False])
def test_pending_forms_survive_reset_and_partial_values_remain_in_history(
    tmp_path: Path, mixed: bool
) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml",
        workflow_bytes=FLOW,
        node_ids=["ask", "echo", "sibling"],
        status=RunStatus.WAITING_FOR_USER,
    )
    fields = get_stage_fields(parse_workflow_yaml(FLOW), registry)[0].inputs
    current = store.create_stage_gate(
        rid, "prepare", kind=StageGateKind.INPUT, fields=fields if mixed else fields[1:]
    )
    store.update_run_inputs(
        rid,
        {"ask.question": "prior", "sibling.b": "keep"},
        sources={"ask.question": "cli", "sibling.b": "stage"},
    )
    unrelated = store.create_stage_gate(rid, "finish")
    cp = store.create_checkpoint(rid, "sibling", "cp_0", "Continue?")
    old = store.create_checkpoint(rid, "ask", "cp_0", "Old?")
    plan = plan_reset(store, registry, rid, ["ask"])
    apply_reset(store, registry, rid, ["ask"], plan.plan_id)
    state = store.get_run_state(rid)
    assert state and state.checkpoints == [cp] and state.stage_gates["finish"] == unrelated
    assert state.run_inputs == {"sibling.b": "keep"} and state.input_sources == {
        "sibling.b": "stage"
    }
    assert not store.answer_checkpoint(rid, "ask", "cp_0", "yes", occurrence_id=old.occurrence_id)
    assert store.answer_checkpoint(rid, "sibling", "cp_0", "yes", occurrence_id=cp.occurrence_id)
    if mixed:
        retired = next(d for d in state.decisions if d.occurrence_id == current.occurrence_id)
        assert retired.outcome == "superseded" and retired.answer == {
            "ask.question": "prior",
            "sibling.b": "keep",
        }
        assert not store.approve_stage_gate(
            rid, "prepare", kind=current.kind, occurrence_id=current.occurrence_id
        )
    else:
        assert state.stage_gates["prepare"] == current
        assert store.approve_stage_gate(
            rid, "prepare", kind=current.kind, occurrence_id=current.occurrence_id
        )
    scheduler = Scheduler(store, FakeExecutor(), registry)
    waiting = asyncio.run(scheduler.resume(rid, options=SchedulerOptions(non_interactive=True)))
    fresh = waiting.stage_gates["prepare"]
    assert fresh.occurrence_id != current.occurrence_id
    assert fresh.fields == (fields if mixed else fields[:1])
    assert waiting.stage_gates["finish"] == unrelated


def test_reset_canceled_run_reopens_only_live_requests_on_resume(tmp_path: Path) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml", workflow_bytes=FLOW, node_ids=["ask", "echo", "sibling"]
    )
    old = store.create_checkpoint(rid, "ask", "cp_0", "Old?")
    other = store.create_stage_gate(rid, "finish")
    store.request_cancel(rid)
    store.update_run_status(rid, RunStatus.CANCELED, error="canceled", finished_at=2)
    plan = plan_reset(store, registry, rid, ["ask"])
    apply_reset(store, registry, rid, ["ask"], plan.plan_id)
    state = store.get_run_state(rid)
    assert (
        state and not state.cancel_requested and state.error is None and state.finished_at is None
    )
    assert not store.approve_stage_gate(
        rid, "finish", kind=other.kind, occurrence_id=other.occurrence_id
    )
    token = store.claim_run(rid, "resume")
    resumed = store.begin_resume(rid, token)
    assert not resumed.checkpoints
    assert resumed.stage_gates["finish"].occurrence_id != other.occurrence_id
    assert not store.answer_checkpoint(rid, "ask", "cp_0", "yes", occurrence_id=old.occurrence_id)
    store.release_ownership(rid, token)


def test_retry_after_explicit_resume_preserves_live_owner(tmp_path: Path) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _completed(store, registry)
    plan = plan_reset(store, registry, rid, ["ask"])
    first = apply_reset(store, registry, rid, plan.roots, plan.plan_id)
    token = store.claim_run(rid, "resume")
    store.begin_resume(rid, token)
    assert apply_reset(store, registry, rid, plan.roots, plan.plan_id) == first
    with pytest.raises(RunOwnershipError, match="different selection"):
        apply_reset(store, registry, rid, ["sibling"], plan.plan_id)
    current = store.get_run_state(rid, owner_token=token)
    assert current and current.status == RunStatus.RUNNING
    store.release_ownership(rid, token)


@pytest.mark.parametrize("mode", ["always", "on_anomaly", "on_failure"])
def test_reset_validator_uses_current_stage_results(tmp_path: Path, mode: str) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    executor = FakeExecutor()
    scheduler = Scheduler(store, executor, registry)
    options = SchedulerOptions(non_interactive=True)
    flow = parse_workflow_yaml(f"""
stages:
  prepare:
    validator: {{op: 'standard_io/agent:StageSupervisor', mode: {mode}}}
nodes:
  root: {{op: 'standard_io/text:Concat', stage: prepare, inputs: {{a: literal}}}}
""")
    first = asyncio.run(scheduler.run(flow, options=options))
    assert first.status == RunStatus.SUCCESS
    validator = stage_validator_node_id("prepare")
    assert first.nodes[validator].attempt == int(mode == "always")
    directory = store.node_dir(first.id, validator)
    (directory / "repair_replay.json").write_text(
        '{"next_turn":3,"next_checkpoint":2,"handled":["root"]}', encoding="utf-8"
    )
    (directory / "graph_patch.json").write_bytes(b"stale proposal")
    plan = plan_reset(store, registry, first.id, ["root"])
    apply_reset(store, registry, first.id, plan.roots, plan.plan_id)
    executor.scripts["root"] = FakeNodeScript(fail=True)
    executor.executions.clear()
    final = asyncio.run(scheduler.resume(first.id, options=options))
    assert final.nodes["root"].status == NodeStatus.FAILED
    assert [r.node_id for r in executor.executions] == ["root", validator]
    assert final.nodes[validator].status == NodeStatus.SUCCESS
    assert not [d for d in final.decisions if d.kind == "dag_changed"]


@pytest.mark.parametrize("selected", ["validator", "producer"])
def test_reset_rechecks_validator_with_cached_stage_nodes(tmp_path: Path, selected: str) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    executor = FakeExecutor()
    scheduler = Scheduler(store, executor, registry)
    options = SchedulerOptions(non_interactive=True)
    flow = parse_workflow_yaml("""
stages:
  source: {}
  prepare:
    validator:
      op: standard_io/agent:StageSupervisor
      mode: always
      inputs: {source: $producer.text}
nodes:
  producer: {op: 'standard_io/text:Concat', stage: source, inputs: {a: upstream}}
  n: {op: 'standard_io/text:Concat', stage: prepare, inputs: {a: literal}}
""")
    asyncio.run(scheduler.run(flow, options=options))
    cached = asyncio.run(scheduler.run(flow, options=options))
    validator = stage_validator_node_id("prepare")
    assert cached.nodes["n"].cache_hit and cached.nodes[validator].cache_hit
    root = validator if selected == "validator" else "producer"
    plan = plan_reset(store, registry, cached.id, [root])
    apply_reset(store, registry, cached.id, plan.roots, plan.plan_id)
    executor.executions.clear()
    done = asyncio.run(scheduler.resume(cached.id, options=options))
    assert done.status == RunStatus.SUCCESS and done.nodes["n"] == cached.nodes["n"]
    expected = [validator] if root == validator else [root, validator]
    assert [record.node_id for record in executor.executions] == expected


@pytest.mark.parametrize("after_commit", [False, True])
def test_recover_edited_reset_once(tmp_path: Path, after_commit: bool) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _completed(store, registry)
    edits = {"ask.question": "", "ask.allow_freeform": False}
    plan = plan_reset(store, registry, rid, ["ask"], overrides=edits)
    assert plan.prefill["ask.question"] == "Pick one"

    def interrupt(*_: Any) -> Never:
        raise OSError("save interrupted")

    with pytest.MonkeyPatch.context() as patch:
        if after_commit:
            patch.setattr(store, "_write_manifest_inputs", interrupt)
        else:
            patch.setattr(ResetApplication, "commit_state", interrupt)
        with pytest.raises(OSError, match="save interrupted"):
            apply_reset(store, registry, rid, ["ask"], plan.plan_id, overrides=edits, source="cli")

    reopened = RunStore(tmp_path)
    receipt = apply_reset(reopened, registry, rid, ["ask"], plan.plan_id, overrides=edits)
    assert receipt.reset and receipt.reset.overrides == edits
    assert receipt.reset.override_sources == dict.fromkeys(edits, "cli")
    assert receipt.reset.cleared_inputs == {"ask.question": "Pick one"}
    assert receipt.input_sources == {"ask.question": "stage"}
    state = reopened.get_run_state(rid)
    assert state and state.status == RunStatus.PENDING and not state.owner_pid
    assert [d for d in state.decisions if d.kind == "node_reset"] == [receipt]
    assert state.run_inputs == {**edits, "sibling.b": "!"}
    assert state.input_sources == {**receipt.reset.override_sources, "sibling.b": "stage"}
    manifest = json.loads((reopened.run_dir(rid) / "run_manifest.json").read_bytes())
    assert manifest["run_inputs"] == state.run_inputs
    assert manifest["input_sources"] == state.input_sources
    assert reopened.reset_execution_state(rid) == ({"ask"}, {"prepare": {"$ask.question"}})
    assert not (reopened.run_dir(rid) / JOURNAL).exists()
    assert (reopened.node_dir(rid, "ask") / "attempts" / plan.plan_id / "result.json").exists()
    assert "prepare" not in state.stage_gates
    assert state.nodes["sibling"].status == NodeStatus.SUCCESS
    assert plan_reset(reopened, registry, rid, ["ask"]).prefill["ask.question"] == ""
