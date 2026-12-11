"""Run reset planning, recovery, and explicit resume."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner
from plynx.api_models import NodeStatus, ResetRequest, RunStatus
from plynx.cas import BlobStore, clean, enforce_cache_budget
from plynx.cli import main
from plynx.engine import Scheduler, SchedulerOptions
from plynx.engine.reset import ResetSelectionError, preview_reset, reset_run
from plynx.registry import PackRegistry
from plynx.server import create_app
from plynx.store.event_log import EventLog
from plynx.store.reset import ARCHIVES, journal_path
from plynx.store.run_store import RunOwnershipError, RunStore
from plynx.workflow.models import execution_node_ids, parse_workflow_yaml
from plynx_sdk.protocol import (
    AgentTurnsManifest,
    DirectoryEntry,
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    ResultDirectoryValue,
    ResultFileValue,
    ResultManifest,
    SideEffect,
)

from tests.fakes import FakeExecutor

GRAPH = b"""
version: 1
stages:
  prepare:
    require_approval: true
    validator:
      op: standard_io/agent:StageSupervisor
      mode: always
  finish:
    validator:
      op: standard_io/agent:StageSupervisor
      inputs: {prompt: '$root.text'}
nodes:
  root:
    op: standard_io/demo:Echo
    stage: prepare
    inputs: {text: 'seed'}
  left:
    op: standard_io/demo:Echo
    stage: prepare
    inputs: {text: '$root.text'}
    meta: {injected_by: __stage_validator__prepare}
  right:
    op: standard_io/demo:WriteText
    stage: finish
    inputs: {text: '$root.text'}
  independent:
    op: standard_io/demo:WriteText
    stage: finish
    inputs: {text: 'other'}
  old:
    op: standard_io/demo:Echo
    stage: prepare
    inputs: {text: '$root.text'}
    meta: {superseded_by: left}
"""

ECHO = b"""
version: 1
nodes:
  root:
    op: standard_io/demo:Echo
    inputs: {text: 'seed'}
"""


def _write_run(store: RunStore, graph: bytes = ECHO, status: RunStatus = RunStatus.SUCCESS) -> str:
    return store.create_run(
        workflow_path="workflow.yaml",
        workflow_bytes=graph,
        node_ids=execution_node_ids(parse_workflow_yaml(graph)),
        status=status,
    )


def _request(store: RunStore, registry: PackRegistry, rid: str, *nodes: str) -> ResetRequest:
    plan = preview_reset(store, registry, rid, nodes)
    return ResetRequest(nodes=list(nodes), plan_id=plan.plan_id)


def test_reset_plan_uses_active_data_edges_and_requires_write_ack(tmp_path: Path) -> None:
    registry = PackRegistry(tmp_path)
    # Register the fixture operation as an external write for both branches.
    from tests.fakes import FakeRegistry

    write_op = registry.get("standard_io/demo:WriteText")
    assert write_op is not None
    ops = FakeRegistry(registry.list_ops())
    ops.register(write_op.model_copy(update={"side_effects": SideEffect.WRITE, "cacheable": False}))
    store = RunStore(tmp_path)
    rid = _write_run(store, GRAPH)
    with pytest.raises(ResetSelectionError, match="superseded"):
        preview_reset(store, ops, rid, ["old"])
    with pytest.raises(ResetSelectionError, match="at least one"):
        preview_reset(store, ops, rid, [])
    plan = preview_reset(store, ops, rid, ["left", "root", "root"])
    assert plan.roots == ["root"]
    assert plan.downstream == ["left", "right"]
    assert plan.validators == ["__stage_validator__finish", "__stage_validator__prepare"]
    assert plan.approvals == ["prepare"]
    assert [write.node_id for write in plan.writes] == ["right"]
    app = create_app(tmp_path, registry=ops)

    async def verify_api() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            path = f"/api/v1/runs/{rid}/reset"
            preview = await client.post(f"{path}/preview", json={"nodes": ["root"]})
            assert preview.json() == plan.model_dump(mode="json")
            body = {"nodes": ["root"], "plan_id": plan.plan_id, "acknowledge_writes": False}
            assert (await client.post(path, json=body)).status_code == 409
            assert not journal_path(store, rid).exists()
            assert store.get_run_status(rid) == RunStatus.SUCCESS
            store.update_node_status(rid, "independent", NodeStatus.SUCCESS)
            body["acknowledge_writes"] = True
            assert (await client.post(path, json=body)).status_code == 409
            fresh = await client.post(f"{path}/preview", json={"nodes": ["root"]})
            body["plan_id"] = fresh.json()["plan_id"]
            applied = await client.post(path, json=body)
            assert applied.status_code == 200, applied.text
            assert applied.json()["status"] == "PENDING"

    asyncio.run(verify_api())
    state = store.get_run_state(rid)
    assert state and state.nodes["independent"].status == NodeStatus.SUCCESS
    assert sum(d.kind == "node_reset" for d in state.decisions) == 1


@pytest.mark.parametrize(
    "status", [RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELED, RunStatus.WAITING_FOR_USER]
)
def test_reset_eligible_statuses_and_same_run_id(tmp_path: Path, status: RunStatus) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _write_run(store, status=status)
    store.update_run_status(rid, status, finished_at=123, error="old")
    store.release_ownership(rid)
    requested = _request(store, registry, rid, "root")
    receipt = reset_run(store, registry, rid, requested, source="cli")
    state = store.get_run_state(rid)
    assert state and receipt.run_id == state.id == rid
    assert state.status == RunStatus.PENDING
    assert state.finished_at is None and state.error is None and state.owner_pid is None
    assert not state.cancel_requested
    assert state.nodes["root"].status == NodeStatus.PENDING
    assert reset_run(store, registry, rid, requested, source="cli") == receipt


@pytest.mark.parametrize("crash", ["first_move", "all_moves", "committed"])
def test_reset_recovers_and_retains_archive_blobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash: str
) -> None:
    store, registry, blobs = (
        RunStore(tmp_path),
        PackRegistry(tmp_path),
        BlobStore.from_workspace(tmp_path),
    )
    rid = _write_run(store)
    node_dir = store.node_dir(rid, "root")
    data = {b"file", b"directory entry", b"input file", b"input directory entry"}
    file_sha, file_size = blobs.put_bytes(b"file")
    dir_sha, dir_size = blobs.put_bytes(b"directory entry")
    in_file_sha, in_file_size = blobs.put_bytes(b"input file")
    in_dir_sha, in_dir_size = blobs.put_bytes(b"input directory entry")
    hashes = (file_sha, dir_sha, in_file_sha, in_dir_sha)
    inputs = InputsManifest(
        inputs={
            "file": InputFileValue("inputs/file/file.txt", in_file_sha, in_file_size),
            "directory": InputDirectoryValue(
                "inputs/directory",
                "input-tree",
                entries=[DirectoryEntry("entry.txt", in_dir_sha, in_dir_size)],
            ),
        }
    )
    (node_dir / "inputs.json").write_text(inputs.to_json(), encoding="utf-8")
    result = ResultManifest(
        status="SUCCESS",
        cache_key="key",
        cache_hit=False,
        started_at=1,
        finished_at=2,
        outputs={
            "file": ResultFileValue(file_sha, file_size, "text/plain", "file.txt"),
            "directory": ResultDirectoryValue(
                "tree", [DirectoryEntry("file.txt", dir_sha, dir_size)]
            ),
        },
    )
    (node_dir / "result.json").write_text(result.to_json(), encoding="utf-8")
    (node_dir / "workdir" / "context.txt").write_text("work", encoding="utf-8")
    (node_dir / "repair_replay.json").write_text("{}", encoding="utf-8")
    (node_dir / "graph_patch.json").write_text("{}", encoding="utf-8")
    request = _request(store, registry, rid, "root")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("simulated interruption")

    with monkeypatch.context() as simulate:
        if crash == "first_move":
            replace = os.replace

            def move_then_fail(src: Path, dst: Path) -> None:
                replace(src, dst)
                if ARCHIVES in Path(dst).parts:
                    fail()

            simulate.setattr(os, "replace", move_then_fail)
        elif crash == "all_moves":
            simulate.setattr(store, "_write_run_manifest_inputs", fail)
        else:
            append = EventLog.append

            def before_notification(self: EventLog, *args, **kwargs):  # type: ignore[no-untyped-def]
                if args[0] == "run_status" and args[1].reset_id is not None:
                    fail()
                return append(self, *args, **kwargs)

            simulate.setattr(EventLog, "append", before_notification)
        with pytest.raises(OSError, match="simulated"):
            reset_run(store, registry, rid, request, source="api")

    assert journal_path(store, rid).is_file()
    enforce_cache_budget(tmp_path, max_size=0)
    assert {blobs.read_bytes(sha) for sha in hashes} == data
    restarted = RunStore(tmp_path)
    receipt = reset_run(restarted, registry, rid, request, source="api")
    archive = node_dir / ARCHIVES / receipt.reset_id
    assert list((node_dir / ARCHIVES).iterdir()) == [archive]
    assert ResultManifest.from_json((archive / "result.json").read_bytes()) == result
    assert not (node_dir / "result.json").exists()
    assert (archive / "workdir" / "context.txt").read_text(encoding="utf-8") == "work"
    assert (archive / "repair_replay.json").exists()
    assert (archive / "graph_patch.json").exists()
    state = restarted.get_run_state(rid)
    assert state and [d.occurrence_id for d in state.decisions if d.kind == "node_reset"] == [
        receipt.reset_id
    ]
    clean(tmp_path)
    enforce_cache_budget(tmp_path, max_size=0)
    assert {blobs.read_bytes(sha) for sha in hashes} == data
    from plynx.cas.materialize import safe_rmtree

    safe_rmtree(archive)
    assert clean(tmp_path).blobs_deleted == len(hashes)


def test_live_wait_handoff_preserves_unrelated_form_and_refuses_active_node(
    tmp_path: Path,
) -> None:
    workflow = b"""
version: 1
nodes:
  first: {op: 'standard_io/interactive:AskChoice'}
  second: {op: 'standard_io/interactive:AskChoice'}
"""
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    scheduler = Scheduler(store, FakeExecutor(), registry)

    async def exercise() -> None:
        task = asyncio.create_task(
            scheduler.run(
                parse_workflow_yaml(workflow),
                workflow_bytes=workflow,
                options=SchedulerOptions(poll_interval=0.01),
            )
        )
        async with asyncio.timeout(5):
            while True:
                runs = await asyncio.to_thread(store.list_runs)
                if runs and runs[0].status == RunStatus.WAITING_FOR_USER:
                    break
                await asyncio.sleep(0.01)
            rid = runs[0].id
            state = await asyncio.to_thread(store.get_run_state, rid)
            assert state and state.owner_pid
            prompts = {cp.node_id: cp for cp in state.checkpoints}
            request = await asyncio.to_thread(_request, store, registry, rid, "first")
            await asyncio.to_thread(
                store.update_node_status, rid, "second", NodeStatus.BUILDING_ENVIRONMENT
            )
            with pytest.raises(RunOwnershipError, match="active work"):
                await asyncio.to_thread(reset_run, store, registry, rid, request, source="api")
            await asyncio.to_thread(
                store.update_node_status, rid, "second", NodeStatus.WAITING_FOR_USER
            )
            request = await asyncio.to_thread(_request, store, registry, rid, "first")
            await asyncio.to_thread(reset_run, store, registry, rid, request, source="api")
            await task
            idle = await asyncio.to_thread(store.get_run_state, rid)
            assert idle and idle.status == RunStatus.PENDING and idle.owner_pid is None
            assert idle.checkpoints == [prompts["second"]]
            assert not store.answer_checkpoint(
                rid, "first", "cp_0", "foo", occurrence_id=prompts["first"].occurrence_id
            )

    asyncio.run(exercise())


def test_cli_reset_successful_agent_and_resume_with_fresh_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "plynx.yaml").write_text("agent: {provider: mock}\n", encoding="utf-8")
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(
        """
version: 1
nodes:
  ask:
    op: standard_io/agent:AgentText
    inputs: {prompt: 'Ask about tone'}
  downstream:
    op: standard_io/demo:Echo
    inputs: {text: '$ask.text'}
  independent:
    op: standard_io/demo:Echo
    inputs: {text: 'keep'}
""",
        encoding="utf-8",
    )

    def use_session(session_id: str) -> None:
        monkeypatch.setenv(
            "PLYNX_MOCK_AGENT_RESPONSES",
            json.dumps(
                [
                    {
                        "status": "needs_input",
                        "session_id": session_id,
                        "questions": [
                            {
                                "id": "tone",
                                "question": "Tone?",
                                "options": ["warm", "direct"],
                                "allow_freeform": False,
                            }
                        ],
                    },
                    {"status": "completed", "session_id": session_id, "outputs": {"text": "same"}},
                ]
            ),
        )

    use_session("original-session")
    runner = CliRunner()
    launched = runner.invoke(main, ["run", str(workflow), "--non-interactive"])
    assert launched.exit_code == 2, launched.output
    store = RunStore(tmp_path)
    rid = store.list_runs()[0].id
    first = runner.invoke(
        main, ["resume", rid, "--non-interactive", "--answer", "ask.cp_0.tone=warm"]
    )
    assert first.exit_code == 0, first.output
    old = store.get_run_state(rid)
    assert old and old.status == RunStatus.SUCCESS
    cp = old.checkpoints[0]
    previous = store.node_dir(rid, "ask")
    plan = runner.invoke(main, ["reset", rid, "ask", "--preview", "--json"])
    assert plan.exit_code == 0, plan.output
    decline = runner.invoke(main, ["reset", rid, "ask"], input="n\n")
    assert decline.exit_code == 0 and (previous / "result.json").is_file()
    applied = runner.invoke(
        main,
        ["reset", rid, "ask", "--plan-id", json.loads(plan.stdout)["plan_id"], "--yes", "--json"],
    )
    assert applied.exit_code == 0, applied.output
    receipt = json.loads(applied.stdout)
    assert receipt["run_id"] == rid and not (previous / "agent_turns.json").exists()
    from fastapi.testclient import TestClient

    with TestClient(create_app(tmp_path)) as client:
        path = f"/api/v1/runs/{rid}"
        snapshot = client.get(path).json()
        assert snapshot["status"] == "PENDING"
        assert not any(
            p["node_id"] == "ask" and p["status"] == "produced" for p in snapshot["recorded_ports"]
        )
        stale = client.post(
            f"{path}/checkpoints/ask/{cp.checkpoint_id}/answer",
            json={"answers": {"tone": "direct"}, "occurrence_id": cp.occurrence_id},
        )
        assert stale.status_code == 409
    archive = previous / ARCHIVES / receipt["reset_id"]
    assert (
        AgentTurnsManifest.from_json((archive / "agent_turns.json").read_bytes())
        .turns[0]
        .session_id
        == "original-session"
    )
    assert (
        ResultManifest.from_json((archive / "result.json").read_bytes())
        .outputs["text"]
        .to_dict()["value"]
        == "same"
    )

    use_session("new-session")
    paused = runner.invoke(main, ["resume", rid, "--non-interactive"])
    assert paused.exit_code == 2, paused.output
    waiting = store.get_run_state(rid)
    assert waiting and waiting.checkpoints[0].checkpoint_id == cp.checkpoint_id
    assert waiting.checkpoints[0].occurrence_id != cp.occurrence_id
    assert not store.answer_checkpoint(
        rid, "ask", cp.checkpoint_id, cp.answer or "", occurrence_id=cp.occurrence_id
    )
    resumed = runner.invoke(
        main, ["resume", rid, "--non-interactive", "--answer", "ask.cp_0.tone=direct"]
    )
    assert resumed.exit_code == 0, resumed.output
    new = store.get_run_state(rid)
    assert new and new.id == rid and new.status == RunStatus.SUCCESS
    assert new.nodes["downstream"].cache_hit
    assert new.nodes["independent"] == old.nodes["independent"]
    assert new.checkpoints[0].answers == {"tone": "direct"}
    assert (
        AgentTurnsManifest.from_json((previous / "agent_turns.json").read_bytes())
        .turns[0]
        .session_id
        == "new-session"
    )
    assert [(d.outcome, d.answer) for d in new.decisions if d.kind == "checkpoint"] == [
        ("superseded", {"tone": "warm"}),
        ("answered", {"tone": "direct"}),
    ]
    reset_events = [e for e in store.event_log(rid).read_after() if e.type == "checkpoint_resolved"]
    assert [event.data.occurrence_id for event in reset_events] == [
        cp.occurrence_id,
        new.checkpoints[0].occurrence_id,
    ]


def test_api_and_cli_resume_conflict_during_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from plynx.engine import reset

    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    run_id = _write_run(store, status=RunStatus.FAILED)
    request = _request(store, registry, run_id, "root")
    app = create_app(tmp_path, registry=registry)
    entered = threading.Event()
    release = threading.Event()
    from plynx.store.reset import start_reset

    def hold(*args, **kwargs):  # type: ignore[no-untyped-def]
        entered.set()
        assert release.wait(10)
        return start_reset(*args, **kwargs)

    monkeypatch.setattr(reset, "start_reset", hold)

    async def exercise() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            path = f"/api/v1/runs/{run_id}"
            resetting = asyncio.create_task(client.post(f"{path}/reset", json=request.model_dump()))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                assert (await client.post(f"{path}/resume")).status_code == 409
                # A second process must see the same claim as the other server route.
                other = await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, "-m", "plynx.cli", "resume", run_id, "--non-interactive"],
                    cwd=tmp_path,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                assert other.returncode == 1 and "owned by live process" in other.stderr, (
                    other.stderr
                )
            finally:
                release.set()
            assert (await resetting).status_code == 200

    asyncio.run(exercise())


def test_schema_four_run_can_reset(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = _write_run(store)
    with store._connect() as conn:
        for name in ("owner_token", "reset_waiter", "reset_waiter_pid"):
            conn.execute(f"ALTER TABLE runs DROP COLUMN {name}")
        conn.execute("ALTER TABLE node_runs DROP COLUMN reset_cache_mode")
        conn.execute("ALTER TABLE stage_gates DROP COLUMN next_fields_json")
        conn.execute("PRAGMA user_version=4")

    migrated, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    with migrated._connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
    request = _request(migrated, registry, rid, "root")
    assert reset_run(migrated, registry, rid, request, source="api").run_id == rid


def test_stage_reset_reviews_default_and_reopens_approval(tmp_path: Path) -> None:
    workflow = b"""
version: 1
stages:
  review:
    require_approval: true
    inputs:
      - {ref: '$root.text', label: 'Message'}
      - {ref: '$side.text', label: 'Other message'}
nodes:
  root:
    op: standard_io/demo:Echo
    stage: review
    inputs: {text: 'default'}
  side:
    op: standard_io/demo:Echo
    stage: review
    inputs: {text: 'keep'}
"""
    from plynx.api_models import StageGateKind, StageGateStatus

    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    scheduler = Scheduler(store, FakeExecutor(), registry)
    opts = SchedulerOptions(non_interactive=True)
    paused = asyncio.run(
        scheduler.run(parse_workflow_yaml(workflow), workflow_bytes=workflow, options=opts)
    )
    rid = paused.id
    old_approval = paused.stage_gates["review"]
    assert store.approve_stage_gate(
        rid, "review", kind=StageGateKind.APPROVAL, occurrence_id=old_approval.occurrence_id
    )
    original = asyncio.run(scheduler.resume(rid, options=opts))
    assert original.status == RunStatus.SUCCESS
    assert original.input_sources == {"root.text": "preset", "side.text": "preset"}
    request = _request(store, registry, rid, "root")
    receipt = reset_run(store, registry, rid, request, source="api")
    assert [field.ref for field in receipt.plan.stage_inputs["review"]] == ["$root.text"]
    idle = store.get_run_state(rid)
    assert idle and idle.run_inputs == {"side.text": "keep"}
    assert idle.input_sources == {"side.text": "preset"}
    assert idle.nodes["side"] == original.nodes["side"]
    assert not store.approve_stage_gate(
        rid, "review", kind=StageGateKind.APPROVAL, occurrence_id=old_approval.occurrence_id
    )
    gate = idle.stage_gates["review"]
    assert gate.kind == StageGateKind.INPUT and gate.fields[0].preset == "default"
    assert store.approve_stage_gate(
        rid,
        "review",
        kind=gate.kind,
        occurrence_id=gate.occurrence_id,
        inputs={"root.text": "changed"},
        sources={"root.text": "stage"},
    )
    assert store.get_run_status(rid) == RunStatus.PENDING
    resumed = asyncio.run(scheduler.resume(rid, options=opts))
    assert resumed.status == RunStatus.WAITING_FOR_USER
    new_approval = resumed.stage_gates["review"]
    assert new_approval.status == StageGateStatus.WAITING
    assert new_approval.occurrence_id != old_approval.occurrence_id
    assert store.approve_stage_gate(
        rid, "review", kind=StageGateKind.APPROVAL, occurrence_id=new_approval.occurrence_id
    )
    assert asyncio.run(scheduler.resume(rid, options=opts)).status == RunStatus.SUCCESS
    assert [
        event.data.occurrence_id
        for event in store.event_log(rid).read_after()
        if event.type == "stage_resolved" and event.data.kind == StageGateKind.APPROVAL
    ] == [
        old_approval.occurrence_id,
        new_approval.occurrence_id,
    ]


def test_reset_plan_lists_unanswered_input_fields_and_independent_roots(tmp_path: Path) -> None:
    graph = b"""
version: 1
nodes:
  first: {op: 'standard_io/demo:Echo'}
  second: {op: 'standard_io/demo:Echo'}
"""
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _write_run(store, graph, RunStatus.WAITING_FOR_USER)
    plan = preview_reset(store, registry, rid, ["second", "first", "first"])
    assert plan.roots == ["first", "second"]
    assert [field.ref for field in plan.stage_inputs["main"]] == ["$first.text", "$second.text"]


def test_reset_replaces_legacy_input_form_and_preserves_other_fields(tmp_path: Path) -> None:
    from plynx.api_models import StageGateKind

    graph = b"""
version: 1
nodes:
  first: {op: 'standard_io/demo:Echo'}
  second: {op: 'standard_io/demo:Echo'}
"""
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _write_run(store, graph, RunStatus.WAITING_FOR_USER)
    original = store.create_stage_gate(rid, "main", kind=StageGateKind.INPUT)
    request = _request(store, registry, rid, "first")
    receipt = reset_run(store, registry, rid, request, source="api")
    assert [field.ref for field in receipt.plan.stage_inputs["main"]] == ["$first.text"]
    current = store.get_stage_gate(rid, "main", kind=StageGateKind.INPUT)
    assert current and current.occurrence_id != original.occurrence_id
    assert [field.ref for field in current.fields] == ["$first.text", "$second.text"]
    assert not store.approve_stage_gate(
        rid, "main", kind=original.kind, occurrence_id=original.occurrence_id
    )
