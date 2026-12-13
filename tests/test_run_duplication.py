"""Fork a patched, paused run, including hard process exits at publication boundaries."""

import asyncio
import json
import multiprocessing
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Never

import pytest
from plynx.api_models import NodeStatus, RunState, RunStatus
from plynx.cas.blob_store import BlobStore
from plynx.cas.clean import clean
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.executor import ExecutionRequest, NodeResult
from plynx.engine.reset import apply_reset, plan_reset
from plynx.registry import PackRegistry
from plynx.store import RunOwnershipError, RunStore, StoreError, duplication
from plynx.store.telemetry import detect_baseline_drift
from plynx.workflow.models import parse_workflow_yaml
from plynx_sdk.agent import load_agent_turns
from plynx_sdk.protocol import ResultFileValue, ResultManifest, ScalarValue

from tests.test_resume import _create_resume_pack, _run_cli

FLOW = b"""
max_injected_nodes: 1
stages:
  prepare:
    require_approval: true
    validator: {op: 'standard_io/agent:StageSupervisor', mode: always, allow_graph_edits: confirm}
  finish: {}
nodes:
  write: {op: 'resume_pack/receipt:Publish', stage: prepare}
  ask: {op: 'resume_pack/questions:Ask', stage: finish, inputs: {prompt: $write.text, provider: mock}}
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
    ops_file.with_name("questions.py").write_text(
        """import json
import os
from pathlib import Path
from typing import TypedDict
from plynx_sdk import AgentOp
from plynx_sdk.agent import load_agent_turns

def provider_turn(*, turn_index, workdir, resume_session_id, user_answers, **kwargs):
    node_dir = workdir.parent
    with Path(os.environ["TEST_PROVIDER_CALLS"]).open("a", encoding="utf-8") as log:
        log.write(json.dumps([node_dir.parents[1].name, turn_index, resume_session_id]) + "\\n")
    if turn_index == 2:
        color = load_agent_turns(node_dir).turns[0].user_answers["color"]
        return {"status": "completed", "outputs": {"text": f"{color} {user_answers['size']}"}}
    return json.loads(os.environ["PLYNX_MOCK_AGENT_RESPONSES"])["ask"][turn_index]

class Ask(AgentOp):
    TITLE = "Ask for a color and size"
    ALLOW_EXTRA_INPUTS = False

    class Outputs(TypedDict):
        text: str

    def run(self, prompt: str, provider: str = "mock", model: str = "") -> Outputs:
        return self.run_agent(prompt=prompt, provider=provider, model=model, mock_responses=provider_turn)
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
                "questions": [{"id": "color", "question": "Which color?"}],
            },
            {
                "status": "needs_input",
                "_files": {"notes.txt": "saved context"},
                "questions": [{"id": "size", "question": "Which size?"}],
            },
        ],
    }
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", json.dumps(mock))
    monkeypatch.setenv("TEST_PROVIDER_CALLS", str(tmp_path / "provider_calls.jsonl"))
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
    parent_session = load_agent_turns(store.node_dir(parent, "ask")).turns[0].session_id
    assert parent_session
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
            assert turns[-1].session_id and turns[-1].session_id != parent_session
            prompt = (store.node_dir(rid, "ask") / "workdir" / "turn_prompt.md").read_text()
            assert all(term in prompt for term in ("Which color?", "red", "Which size?", size))
            assert store.get_run_state(parent) == paused
        else:
            assert turns[-1].session_id == parent_session
    completed = store.get_run_state(parent)
    assert completed and completed.status == RunStatus.SUCCESS
    duplicate = _run_cli(tmp_path, "duplicate", parent)
    assert duplicate.returncode == 0, duplicate.stderr
    copy = store.get_run_state(duplicate.stdout.strip())
    assert copy and copy.parent_run_id == parent and copy.status == RunStatus.SUCCESS
    assert copy.finished_at == copy.created_at
    assert copy.nodes == completed.nodes
    assert copy.recorded_ports == completed.recorded_ports
    assert store.get_run_state(parent) == completed
    with pytest.raises(RunOwnershipError, match="already succeeded"):
        store.claim_run(copy.id, "resume")

    assert executions == [(child.id, "ask"), (parent, "ask")]
    assert (tmp_path / "writes").read_text().splitlines() == ["Choose"]
    assert _provider_calls(tmp_path) == [
        [parent, 0, None],
        [parent, 1, parent_session],
        [child.id, 2, None],
        [parent, 2, parent_session],
    ]


def _provider_calls(root: Path) -> list[list[Any]]:
    return [json.loads(line) for line in (root / "provider_calls.jsonl").read_text().splitlines()]


def test_cli_duplicate_reset_resume_and_clean(tmp_path: Path, paused: RunState) -> None:
    store = RunStore(tmp_path)
    parent = paused.id
    parent_turns = load_agent_turns(store.node_dir(parent, "ask"))
    parent_session = parent_turns.turns[0].session_id
    assert parent_session
    receipt_bytes = (store.node_dir(parent, "write") / "result.json").read_bytes()
    writes = tmp_path / "writes"
    initial_calls = _provider_calls(tmp_path)
    assert writes.read_text().splitlines() == ["Choose"]

    duplicate = _run_cli(tmp_path, "duplicate", parent[:-2])
    assert duplicate.returncode == 0, duplicate.stderr
    child = _assert_child(store, paused, duplicate.stdout.strip())
    assert writes.read_text().splitlines() == ["Choose"]
    assert _provider_calls(tmp_path) == initial_calls

    reset = _run_cli(tmp_path, "reset", child.id, "ask", stdin_text="y\n")
    assert reset.returncode == 0, reset.stderr
    pending = store.get_run_state(child.id)
    assert pending and pending.status == RunStatus.PENDING
    (receipt,) = [decision for decision in pending.decisions if decision.kind == "node_reset"]
    assert receipt.reset and receipt.reset.roots == ["ask"] and not receipt.reset.external_writes
    assert (store.node_dir(child.id, "ask") / "attempts" / receipt.occurrence_id).is_dir()

    resumed = _run_cli(tmp_path, "resume", child.id, "--non-interactive")
    assert resumed.returncode == 2, resumed.stderr
    waiting = store.get_run_state(child.id)
    assert waiting and waiting.status == RunStatus.WAITING_FOR_USER
    assert waiting.checkpoints[-1].checkpoint_id == "cp_0"
    assert waiting.checkpoints[-1].occurrence_id != child.checkpoints[-2].occurrence_id
    child_resume = ("resume", child.id, "--non-interactive")
    child_answered = _run_cli(tmp_path, *child_resume, "--answer", "ask.cp_0.color=blue")
    assert child_answered.returncode == 2, child_answered.stdout + child_answered.stderr
    child_resumed = _run_cli(tmp_path, *child_resume, "--answer", "ask.cp_1.size=small")
    assert child_resumed.returncode == 0, child_resumed.stdout + child_resumed.stderr
    assert store.get_run_state(parent) == paused
    assert load_agent_turns(store.node_dir(parent, "ask")) == parent_turns

    parent_resumed = _run_cli(
        tmp_path, "resume", parent, "--non-interactive", "--answer", "ask.cp_1.size=large"
    )
    assert parent_resumed.returncode == 0, parent_resumed.stdout + parent_resumed.stderr
    for run_id, color, size in ((parent, "red", "large"), (child.id, "blue", "small")):
        final = store.get_run_state(run_id)
        assert final and final.status == RunStatus.SUCCESS
        assert [cp.answers for cp in final.checkpoints if cp.node_id == "ask"] == [
            {"color": color},
            {"size": size},
        ]
        color_history = [
            (d.outcome, d.answer)
            for d in final.decisions
            if d.node_id == "ask" and d.checkpoint_id == "cp_0"
        ]
        expected_history = [("answered", {"color": color})]
        if run_id == child.id:
            expected_history.insert(0, ("superseded", {"color": "red"}))
            assert final.parent_run_id == parent
            assert final.decisions[0].kind == "duplicated_from"
            assert receipt in final.decisions
        else:
            assert final.parent_run_id is None
            assert not any(d.kind in ("duplicated_from", "node_reset") for d in final.decisions)
        assert color_history == expected_history
        result = ResultManifest.from_json(
            (store.node_dir(run_id, "ask") / "result.json").read_bytes()
        )
        assert result.outputs["text"] == ScalarValue(value=f"{color} {size}")
        assert (store.node_dir(run_id, "write") / "result.json").read_bytes() == receipt_bytes
    child_session = load_agent_turns(store.node_dir(child.id, "ask")).turns[0].session_id
    assert child_session and child_session != parent_session
    assert _provider_calls(tmp_path)[len(initial_calls) :] == [
        [child.id, 0, None],
        [child.id, 1, child_session],
        [child.id, 2, child_session],
        [parent, 2, parent_session],
    ]
    assert writes.read_text().splitlines() == ["Choose"]

    # Expire only the source. The write receipt has no cache entry to keep it alive.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE runs SET created_at=? WHERE id=?", (time.time() - 2 * 86400, parent))
    blobs = BlobStore.from_workspace(tmp_path)
    orphan, _ = blobs.put_bytes(b"unreferenced")
    assert clean(tmp_path, days=1).runs_deleted == 1
    assert store.get_run_state(parent) is None and not store.run_dir(parent).exists()
    assert not blobs.blob_path(orphan).exists()
    (retained,) = store.list_runs()
    assert retained.id == child.id and retained.parent_run_id == parent
    child_receipt = ResultManifest.from_json(
        (store.node_dir(child.id, "write") / "result.json").read_bytes()
    ).outputs["receipt"]
    assert isinstance(child_receipt, ResultFileValue)
    assert blobs.read_bytes(child_receipt.sha256) == b"Choose"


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
    store.update_run_status(rid, RunStatus.RUNNING)
    with pytest.raises(RunOwnershipError):
        store.duplicate_run(rid)
    assert len(store.list_runs()) == 1


@pytest.mark.parametrize("status", [RunStatus.PENDING, RunStatus.FAILED, RunStatus.CANCELED])
def test_duplicate_idle_run(tmp_path: Path, status: RunStatus) -> None:
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml",
        workflow_bytes=FLOW,
        node_ids=["write", "ask"],
        status=RunStatus.PENDING,
    )
    if status == RunStatus.CANCELED:
        store.request_cancel(rid)
        with pytest.raises(RunOwnershipError):
            store.duplicate_run(rid)
    error = "Operation failed" if status == RunStatus.FAILED else None
    store.update_run_status(rid, status, error=error)
    before = store.get_run_state(rid)
    child = store.get_run_state(store.duplicate_run(rid))
    assert before and child and child.parent_run_id == rid
    assert child.status == status and child.nodes == before.nodes and child.error == error
    assert child.finished_at == (None if status == RunStatus.PENDING else child.created_at)
    assert not child.cancel_requested
    assert store.get_run_state(rid) == before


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


def test_cli_resume_of_duplicated_reset_run_preserves_downstream_cache_hit(
    tmp_path: Path,
) -> None:
    store = RunStore(tmp_path)
    registry = PackRegistry(tmp_path)
    workflow = parse_workflow_yaml(
        b"""
nodes:
  pick: {op: 'standard_io/interactive:AskChoice', inputs: {options_csv: 'same,other'}}
  echo: {op: 'standard_io/demo:Echo', inputs: {text: $pick.choice}}
"""
    )
    first = asyncio.run(
        Scheduler(store, LocalExecutor(tmp_path), registry).run(
            workflow,
            workflow_path="flow.yaml",
            options=SchedulerOptions(answers={"pick.cp_0": "same"}, non_interactive=True),
        )
    )
    assert first.status == RunStatus.SUCCESS
    plan = plan_reset(store, registry, first.id, ["pick"])
    apply_reset(store, registry, first.id, ["pick"], plan.plan_id)
    child_id = store.duplicate_run(first.id)

    resumed = _run_cli(
        tmp_path,
        "resume",
        child_id,
        "--non-interactive",
        "--answer",
        "pick.cp_0=same",
    )
    assert resumed.returncode == 0, resumed.stderr
    child = store.get_run_state(child_id)
    assert child is not None and child.status == RunStatus.SUCCESS
    assert not child.nodes["pick"].cache_hit
    assert child.nodes["echo"].cache_hit


def test_duplicate_preserves_combined_logs_ordered(tmp_path: Path) -> None:
    """plynx duplicate copies combined.jsonl so GET .../logs/all returns ordered=True on child."""
    import httpx
    from plynx.server import create_app

    store = RunStore(tmp_path)
    registry = PackRegistry(tmp_path)
    workflow = parse_workflow_yaml(
        b"""
version: 1
nodes:
  echo:
    op: standard_io/demo:Echo
    inputs:
      text: hello-dup
"""
    )
    parent = asyncio.run(
        Scheduler(store, LocalExecutor(tmp_path), registry).run(
            workflow,
            workflow_path="flow.yaml",
            options=SchedulerOptions(non_interactive=True),
        )
    )
    assert parent.status == RunStatus.SUCCESS

    parent_combined = store.run_dir(parent.id) / "logs" / "echo.combined.jsonl"
    assert parent_combined.is_file()
    parent_combined.write_text(
        '{"seq":1,"ts":100.0,"source":"stdout","text":"from-parent"}\n',
        encoding="utf-8",
    )

    child_id = store.duplicate_run(parent.id)
    child_combined = store.run_dir(child_id) / "logs" / "echo.combined.jsonl"
    assert child_combined.is_file()
    assert child_combined.read_text(encoding="utf-8") == parent_combined.read_text(encoding="utf-8")

    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/runs/{child_id}/nodes/echo/logs/all")
            assert resp.status_code == 200
            data = resp.json()
            assert data["ordered"] is True
            assert data["next_seq"] == 1
            assert [(e["seq"], e["source"], e["text"]) for e in data["entries"]] == [
                (1, "stdout", "from-parent")
            ]

    asyncio.run(_check())
