"""Fork a patched, paused run, including hard process exits at publication boundaries."""

import asyncio
import json
import multiprocessing
import os
import sqlite3
from pathlib import Path
from typing import Any, Never

import pytest
from plynx.api_models import NodeStatus, RunState, RunStatus
from plynx.cas.blob_store import BlobStore
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.executor import ExecutionRequest, NodeResult
from plynx.registry import PackRegistry
from plynx.store import RunOwnershipError, RunStore, StoreError, duplication
from plynx.store.telemetry import detect_baseline_drift
from plynx.workflow.models import parse_workflow_yaml
from plynx_sdk.agent import load_agent_turns
from plynx_sdk.protocol import ResultFileValue, ResultManifest

from tests.test_resume import _create_resume_pack

FLOW = b"""
max_injected_nodes: 1
stages:
  prepare:
    require_approval: true
    validator: {op: 'standard_io/agent:StageSupervisor', mode: always, allow_graph_edits: confirm}
  finish: {}
nodes:
  write: {op: 'resume_pack/receipt:Publish', stage: prepare}
  ask: {op: 'standard_io/agent:AgentText', stage: finish, inputs: {prompt: $write.text}}
"""


@pytest.fixture
def paused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunState:
    ops_file = _create_resume_pack(tmp_path, tmp_path / "writes")
    ops_file.with_name("receipt.py").write_text(
        """from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op, SideEffect

class Publish(Op):
    TITLE = "Append a line and return its receipt"
    SIDE_EFFECTS = SideEffect.WRITE

    class Outputs(TypedDict):
        text: str
        receipt: Path

    def run(self, text: str, destination: str) -> Outputs:
        with Path(destination).open("a", encoding="utf-8") as handle:
            handle.write(text + "\\n")
        receipt = Path("receipt.txt")
        receipt.write_text(text, encoding="utf-8")
        return {"text": text, "receipt": receipt}
""",
        encoding="utf-8",
    )
    validator = "__stage_validator__prepare"
    mock = {
        validator: {
            "status": "propose_patch",
            "graph_patch": {
                "reason": "Append an instruction before asking.",
                "add_nodes": {
                    "extra": {
                        "op": "standard_io/text:Concat",
                        "stage": "finish",
                        "inputs": {"a": "$write.text", "b": " please"},
                    }
                },
                "rewire_inputs": {"ask": {"prompt": "$extra.text"}},
            },
            "outputs": {"summary": "Added the instruction."},
        },
        "ask": [
            {
                "status": "needs_input",
                "session_id": "source-session",
                "questions": [{"id": "color", "question": "Which color?"}],
            },
            {
                "status": "needs_input",
                "_files": {"notes.txt": "saved context"},
                "questions": [{"id": "size", "question": "Which size?"}],
            },
            {"status": "completed", "outputs": {"text": "Finished"}},
        ],
    }
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", json.dumps(mock))
    store = RunStore(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path), PackRegistry(tmp_path))
    opts = SchedulerOptions(non_interactive=True, agent_provider="mock")
    initial = asyncio.run(
        scheduler.run(
            parse_workflow_yaml(FLOW),
            workflow_bytes=FLOW,
            layout_bytes=b'{"schema":1,"nodes":{"ask":{"x":4,"y":8}}}',
            options=SchedulerOptions(
                non_interactive=True,
                agent_provider="mock",
                run_inputs={"write.text": "Choose", "write.destination": str(tmp_path / "writes")},
            ),
        )
    )
    assert initial.status == RunStatus.WAITING_FOR_USER, initial
    (patch,) = initial.checkpoints
    assert patch.graph_patch
    gated = asyncio.run(
        scheduler.resume(initial.id, options=opts, patch_answers=[(patch, "Approve Patch")])
    )
    first = asyncio.run(
        scheduler.resume(initial.id, options=opts, gates=[gated.stage_gates["prepare"]])
    )
    assert first.checkpoints[-1].node_id == "ask"
    second = asyncio.run(
        scheduler.resume(
            initial.id,
            options=SchedulerOptions(non_interactive=True, answers={"ask.cp_0": {"color": "red"}}),
        )
    )
    assert second.status == RunStatus.WAITING_FOR_USER
    assert second.checkpoints[-1].answer is None and second.checkpoints[-1].checkpoint_id == "cp_1"
    return second


def _assert_child(store: RunStore, source: RunState, child_id: str) -> RunState:
    child = store.get_run_state(child_id, include_recorded_ports=True)
    assert child and child.id != source.id and child.parent_run_id == source.id
    assert child.status == RunStatus.WAITING_FOR_USER and child.owner_pid is None
    assert child.workflow_snapshot == source.workflow_snapshot
    assert (
        child.workflow_sha256 == source.workflow_sha256
        and child.layout_snapshot == source.layout_snapshot
    )
    assert child.run_inputs == source.run_inputs and child.input_sources == source.input_sources
    assert child.nodes == source.nodes
    assert child.decisions[0].kind == "duplicated_from" and source.id in str(
        child.decisions[0].label
    )
    assert [d.sequence for d in child.decisions] == list(range(1, len(child.decisions) + 1))
    assert {d.occurrence_id for d in child.decisions}.isdisjoint(
        d.occurrence_id for d in source.decisions
    )
    (applied,) = [d for d in child.decisions if d.kind == "dag_changed"]
    patch_cp = next(cp for cp in child.checkpoints if cp.node_id == applied.node_id)
    assert applied.occurrence_id == patch_cp.occurrence_id
    assert child.stage_gates["prepare"].occurrence_id != source.stage_gates["prepare"].occurrence_id
    assert [cp.model_dump(exclude={"occurrence_id"}) for cp in child.checkpoints] == [
        cp.model_dump(exclude={"occurrence_id"}) for cp in source.checkpoints
    ]
    assert child.checkpoints[-1].answers is None
    assert child.checkpoints[-2].answers == {"color": "red"}
    parent_dir, child_dir = store.run_dir(source.id), store.run_dir(child_id)
    manifest = json.loads((child_dir / "run_manifest.json").read_bytes())
    assert manifest["parent_run_id"] == source.id and manifest["run_id"] == child_id
    assert manifest["workflow_sha256"] == child.workflow_sha256
    assert (
        manifest["run_inputs"] == child.run_inputs
        and manifest["input_sources"] == child.input_sources
    )
    for name in (
        ".workflow.baseline.yaml",
        ".workflow.accepted.yaml",
        "layout.snapshot.json",
        "nodes/__stage_validator__prepare/graph_patch.applied.json",
        "nodes/__stage_validator__prepare/repair_replay.json",
        "nodes/write/result.json",
    ):
        assert (child_dir / name).read_bytes() == (parent_dir / name).read_bytes()
    assert (child_dir / "nodes/ask/workdir/notes.txt").read_text() == "saved context"
    assert not (child_dir / "nodes/write/workdir").exists()
    receipt = ResultManifest.from_json(
        (child_dir / "nodes/write/result.json").read_bytes()
    ).outputs["receipt"]
    assert isinstance(receipt, ResultFileValue)
    assert BlobStore.from_workspace(store.workspace_root).read_bytes(receipt.sha256) == b"Choose"
    assert all(
        turn.session_id is None for turn in load_agent_turns(store.node_dir(child_id, "ask")).turns
    )
    (event,) = store.event_log(child_id).read_after()
    assert event.seq == 1 and event.type == "run_status" and event.data.run_id == child_id
    return child


def test_duplicate_paused_agent(
    tmp_path: Path, paused: RunState, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = RunStore(tmp_path)
    executions: list[tuple[str, str]] = []
    execute = LocalExecutor.run

    async def count(self: LocalExecutor, request: ExecutionRequest) -> NodeResult:
        executions.append((request.run_id, request.node_id))
        return await execute(self, request)

    monkeypatch.setattr(LocalExecutor, "run", count)
    parent = paused.id
    events = store.event_log(parent).read_after()
    source_path = store.run_dir(parent) / "workflow.snapshot.yaml"
    accepted = source_path.read_bytes()
    # The accepted snapshot wins over a draft on disk.
    source_path.write_bytes(accepted + b"# draft\n")
    child = _assert_child(store, paused, store.duplicate_run(parent))
    assert (store.run_dir(child.id) / "workflow.snapshot.yaml").read_bytes() == accepted
    assert source_path.read_bytes() == accepted + b"# draft\n"
    source_path.write_bytes(accepted)
    assert store.event_log(parent).read_after() == events
    assert store.get_run_state(parent) == paused
    assert not executions and (tmp_path / "writes").read_text().splitlines() == ["Choose"]
    assert detect_baseline_drift(store, min_occurrences=2) == []
    (alert,) = detect_baseline_drift(store, min_occurrences=1)
    assert alert.occurrences == 1 and alert.injected_op == "standard_io/text:Concat"

    scheduler = Scheduler(store, LocalExecutor(tmp_path), PackRegistry(tmp_path))
    candidate = (
        accepted
        + b"  another: {op: 'standard_io/text:Concat', stage: finish, inputs: {a: again}}\n"
    )
    child_snap = store.run_dir(child.id) / "workflow.snapshot.yaml"
    child_snap.write_bytes(candidate)
    with pytest.raises(StoreError, match="max_injected_nodes=1"):
        asyncio.run(scheduler.resume(child.id, options=SchedulerOptions(non_interactive=True)))
    child_snap.write_bytes(accepted)
    assert not store.answer_checkpoint(
        child.id,
        "ask",
        "cp_1",
        '{"size":"wrong"}',
        occurrence_id=paused.checkpoints[-1].occurrence_id,
    )
    for rid, size in ((child.id, "small"), (parent, "large")):
        done = asyncio.run(
            scheduler.resume(
                rid,
                options=SchedulerOptions(
                    non_interactive=True, answers={"ask.cp_1": {"size": size}}
                ),
            )
        )
        assert done.status == RunStatus.SUCCESS, done
        assert done.checkpoints[-1].answers == {"size": size}
        turns = load_agent_turns(store.node_dir(rid, "ask")).turns
        assert turns[-2].user_answers == {"size": size}
        if rid == child.id:
            assert turns[-1].session_id and turns[-1].session_id != "source-session"
            prompt = (store.node_dir(rid, "ask") / "workdir" / "turn_prompt.md").read_text()
            assert all(term in prompt for term in ("Which color?", "red", "Which size?", size))
            assert store.get_run_state(parent) == paused
        else:
            assert turns[-1].session_id == "source-session"
    assert executions == [(child.id, "ask"), (parent, "ask")]
    assert (tmp_path / "writes").read_text().splitlines() == ["Choose"]


def _crash_copy(root: Path, parent: str, when: str) -> None:
    store = RunStore(root)

    def die(*args: Any, **kwargs: Any) -> Never:
        os._exit(73)

    def rename_and_die(source: Path, destination: Path) -> Never:
        os.rename(source, destination)
        die()

    with pytest.MonkeyPatch.context() as patch:
        if when == "staged":
            patch.setattr(duplication, "copy_records", die)
        elif when == "renamed":
            patch.setattr(Path, "rename", rename_and_die)
        else:
            patch.setattr(store, "release_ownership", die)
        store.duplicate_run(parent)


@pytest.mark.parametrize("when", ["staged", "renamed", "committed"])
def test_recover_interrupted_copy(tmp_path: Path, paused: RunState, when: str) -> None:
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_copy, args=(tmp_path, paused.id, when)
    )
    process.start()
    try:
        process.join(20)
        assert process.exitcode == 73
    finally:
        if process.is_alive():
            process.terminate()
            process.join()
    store = RunStore(tmp_path)
    assert len(store.list_runs()) == (2 if when == "committed" else 1)
    assert store.reconcile_dead_owners() == []
    assert store.reconcile_dead_owners() == []
    children = [r.id for r in store.list_runs() if r.id != paused.id]
    assert set(p.name for p in store.runs_dir.iterdir()) == {paused.id, *children}
    assert not list(store.plynx_dir.glob("duplicate-*"))
    if when == "committed":
        (child,) = children
        _assert_child(store, paused, child)
    else:
        assert children == []
    assert store.get_run_state(paused.id) == paused
    assert (tmp_path / "writes").read_text().splitlines() == ["Choose"]


def test_duplicate_claim_and_schema_six_migration(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml",
        workflow_bytes=FLOW,
        node_ids=["write", "ask"],
        status=RunStatus.WAITING_FOR_USER,
    )
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("ALTER TABLE runs DROP COLUMN parent_run_id")
        conn.execute("ALTER TABLE runs DROP COLUMN duplicating_child_id")
        conn.execute("PRAGMA user_version=6")
    store = RunStore(tmp_path)
    assert store.list_runs()[0].parent_run_id is None
    cp = store.create_checkpoint(rid, "ask", "cp_0", "Continue?", options=["yes"])
    gate = store.create_stage_gate(rid, "prepare")
    token = store.claim_run(rid, "duplicate")
    with pytest.raises(RunOwnershipError):
        store.claim_run(rid, "resume")
    assert not store.answer_checkpoint(rid, "ask", "cp_0", "yes", occurrence_id=cp.occurrence_id)
    assert not store.approve_stage_gate(
        rid, "prepare", kind=gate.kind, occurrence_id=gate.occurrence_id
    )
    with pytest.raises(RunOwnershipError):
        store.update_run_inputs(rid, {"write.text": "changed"})
    with pytest.raises(RunOwnershipError):
        store.request_cancel(rid)
    store.release_ownership(rid, token)
    for active in (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT):
        store.update_node_status(rid, "write", active)
        with pytest.raises(RunOwnershipError, match="active node"):
            store.duplicate_run(rid)
    store.update_node_status(rid, "write", NodeStatus.PENDING)
    for status in (
        RunStatus.PENDING,
        RunStatus.SUCCESS,
        RunStatus.FAILED,
        RunStatus.CANCELED,
        RunStatus.RUNNING,
    ):
        store.update_run_status(rid, status)
        with pytest.raises(RunOwnershipError):
            store.duplicate_run(rid)
    assert len(store.list_runs()) == 1


def test_only_new_splices_count_for_children_and_grandchildren(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    baseline = b"nodes:\n  start: {op: 'standard_io/demo:Echo', inputs: {text: go}}\n"
    parent = store.create_run(
        workflow_path="flow.yaml",
        workflow_bytes=baseline,
        node_ids=["start"],
        status=RunStatus.WAITING_FOR_USER,
    )
    injected = b"  one: {op: 'standard_io/text:Concat', inputs: {a: $start.text}}\n"
    store.update_workflow_snapshot(parent, baseline + injected)
    store.add_node_runs(parent, ["one"])
    store.create_checkpoint(parent, "start", "cp_0", "Continue?", options=["yes"])
    child = store.duplicate_run(parent)
    assert detect_baseline_drift(store, min_occurrences=2) == []
    # Another node in the child independently introduces the same structural signature.
    store.update_workflow_snapshot(child, baseline + injected + injected.replace(b"one:", b"two:"))
    store.add_node_runs(child, ["two"])
    grandchild = store.duplicate_run(child)
    assert store.list_runs()[0].id == grandchild and store.list_runs()[0].parent_run_id == child
    (alert,) = detect_baseline_drift(store, min_occurrences=2)
    assert alert.occurrences == 2 and alert.window_runs == 3


def test_missing_completed_result_aborts_copy(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="workflow.yaml",
        workflow_bytes=FLOW,
        node_ids=["write", "ask"],
        status=RunStatus.WAITING_FOR_USER,
    )
    store.update_node_status(rid, "write", NodeStatus.SUCCESS)
    cp = store.create_checkpoint(rid, "ask", "cp_0", "Continue?", options=["yes"])
    with pytest.raises(FileNotFoundError, match=r"result\.json"):
        store.duplicate_run(rid)
    assert [run.id for run in store.list_runs()] == [rid]
    assert set(store.runs_dir.iterdir()) == {store.run_dir(rid)}
    assert not list(store.plynx_dir.glob("duplicate-*"))
    assert store.answer_checkpoint(rid, "ask", "cp_0", "yes", occurrence_id=cp.occurrence_id)
