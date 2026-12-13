"""Per-operation ownership at the reset/resume boundary."""

import asyncio
import multiprocessing
import os
import sqlite3
import subprocess
import sys
import threading
from multiprocessing.connection import Connection
from multiprocessing.synchronize import Barrier, Event
from pathlib import Path
from typing import Any, Literal, Never

import httpx
import pytest
from plynx.api_models import NodeStatus, RunState, RunStatus
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.reset import claim_reset, plan_reset
from plynx.registry import PackRegistry
from plynx.server import create_app
from plynx.store import RunOwnershipError, RunStore
from plynx.store.node_reset import ResetApplication
from plynx.workflow.models import parse_workflow_yaml

from tests.fakes.fake_executor import FakeExecutor

ECHO = b"""
nodes:
  a: {op: 'standard_io/demo:Echo', inputs: {text: hello}}
  b: {op: 'standard_io/demo:Echo', inputs: {text: other}}
"""


def _create(store: RunStore, status: RunStatus) -> str:
    return store.create_run(
        workflow_path="wf.yaml", workflow_bytes=ECHO, node_ids=["a", "b"], status=status
    )


def _evidence(store: RunStore, rid: str) -> tuple[RunState | None, dict[Path, bytes]]:
    return store.get_run_state(rid), {
        p: p.read_bytes() for p in store.run_dir(rid).rglob("*") if p.is_file()
    }


@pytest.mark.parametrize("automatic", [False, True])
def test_server_resume_owns_handoff_before_scheduler_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    app = create_app(tmp_path, executor_factory=lambda _: FakeExecutor())
    server = app.state.server
    store = server.store
    rid = _create(store, RunStatus.WAITING_FOR_USER)
    plan = plan_reset(store, server.registry, rid, ["a"])
    entered, proceed = asyncio.Event(), asyncio.Event()
    resume = Scheduler.resume
    acquired: list[str] = []
    claim_run = store.claim_run

    def record_claim(run_id: str, operation: str) -> str:
        token: str = claim_run(run_id, operation)
        acquired.append(token)
        return token

    monkeypatch.setattr(store, "claim_run", record_claim)

    async def delayed(self: Scheduler, run_id: str, **kwargs: Any) -> RunState:
        assert acquired == [kwargs["claim"]]
        entered.set()
        await proceed.wait()
        return await resume(self, run_id, **kwargs)

    monkeypatch.setattr(Scheduler, "resume", delayed)

    async def race() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            if automatic:
                await server.auto_resume_if_unowned(rid)
            else:
                assert (await client.post(f"/runs/{rid}/resume")).status_code == 200
            await entered.wait()
            (task,) = server.background_tasks
            before = _evidence(store, rid)
            reset = await client.post(
                f"/runs/{rid}/reset/apply", json={"roots": plan.roots, "plan_id": plan.plan_id}
            )
            assert reset.status_code == 409
            assert (await client.post(f"/runs/{rid}/resume")).status_code == 409
            await server.auto_resume_if_unowned(rid)
            assert server.background_tasks == {task}
            assert _evidence(store, rid) == before
            proceed.set()
            assert (await task).status == RunStatus.SUCCESS
            assert len(acquired) == 1

    asyncio.run(asyncio.wait_for(race(), 10))


def test_server_reset_excludes_cli_and_api_before_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(tmp_path)
    store = app.state.store
    rid = _create(store, RunStatus.WAITING_FOR_USER)
    cp = store.create_checkpoint(rid, "b", "cp_0", "Ready?", options=["yes"])
    gate = store.create_stage_gate(rid, "main")
    plan = plan_reset(store, app.state.registry, rid, ["a"])
    entered, release = threading.Event(), threading.Event()
    apply_node_reset = store.apply_node_reset

    def hold_reset(run_id: str, token: str, application: ResetApplication) -> None:
        entered.set()
        assert release.wait(timeout=15)
        apply_node_reset(run_id, token, application)

    monkeypatch.setattr(store, "apply_node_reset", hold_reset)

    async def race() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            winner = asyncio.create_task(
                client.post(
                    f"/runs/{rid}/reset/apply", json={"roots": plan.roots, "plan_id": plan.plan_id}
                )
            )
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                before = _evidence(store, rid)
                # The CLI runs in a second process while the server holds its claim.
                child = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "plynx.cli",
                    "resume",
                    rid,
                    "--approve-stage",
                    "main",
                    "--non-interactive",
                    cwd=tmp_path,
                    stderr=subprocess.PIPE,
                )
                _, err = await child.communicate()
                assert child.returncode == 1 and b"owned by live process" in err
                assert (await client.post(f"/runs/{rid}/resume")).status_code == 409
                assert (
                    await client.post(
                        f"/runs/{rid}/checkpoints/b/cp_0/answer",
                        json={"answer": "yes", "occurrence_id": cp.occurrence_id},
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/runs/{rid}/stages/main/approve",
                        json={"occurrence_id": gate.occurrence_id},
                    )
                ).status_code == 409
                assert _evidence(store, rid) == before
            finally:
                release.set()
                result = await winner
            assert result.status_code == 200, result.text
            assert result.json()["run"]["status"] == "PENDING"

    asyncio.run(asyncio.wait_for(race(), 15))


@pytest.mark.parametrize(
    "status", [RunStatus.WAITING_FOR_USER, RunStatus.FAILED, RunStatus.CANCELED, RunStatus.SUCCESS]
)
def test_reset_rechecks_plan_and_all_nodes(tmp_path: Path, status: RunStatus) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _create(store, status)
    plan = plan_reset(store, registry, rid, ["a"])
    with claim_reset(store, registry, rid, ["a"], plan.plan_id) as confirmed:
        assert confirmed == plan
    for active in (NodeStatus.BUILDING_ENVIRONMENT, NodeStatus.RUNNING):
        store.update_node_status(rid, "b", active)
        before = _evidence(store, rid)
        with (
            pytest.raises(RunOwnershipError, match="active node 'b'"),
            claim_reset(store, registry, rid, ["a"], plan.plan_id),
        ):
            pytest.fail("unrelated work is active")
        assert _evidence(store, rid) == before
    store.update_node_status(rid, "b", NodeStatus.SUCCESS)
    with (
        pytest.raises(RunOwnershipError, match="plan changed"),
        claim_reset(store, registry, rid, ["a"], plan.plan_id),
    ):
        pytest.fail("confirmed a stale plan")
    current = plan_reset(store, registry, rid, ["a"])
    with claim_reset(store, registry, rid, ["a"], current.plan_id):
        pass


@pytest.mark.parametrize("stage_gate", [False, True])
@pytest.mark.parametrize("duplicate", [False, True])
def test_idle_claim_drains_live_scheduler_and_preserves_forms(
    tmp_path: Path, stage_gate: bool, duplicate: bool
) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    executor = FakeExecutor()
    scheduler = Scheduler(store, executor, registry)
    if stage_gate:
        workflow = b"stages: {main: {require_approval: true}}\n" + ECHO
    else:
        workflow = b"""
nodes:
  a: {op: 'standard_io/interactive:AskChoice', inputs: {question: 'Pick?', options_csv: 'yes,no'}}
  b: {op: 'standard_io/interactive:AskChoice', inputs: {question: 'Other?', options_csv: 'yes,no'}}
"""
    rid = "live_wait"
    prompts: set[str] = set()
    ready = asyncio.Event()

    async def park(name: str, *_: Any) -> Never:
        prompts.add(name)
        if stage_gate or len(prompts) == 2:
            ready.set()
        await asyncio.Future[Never]()

    async def scenario() -> None:
        task = asyncio.create_task(
            scheduler.run(
                parse_workflow_yaml(workflow),
                run_id=rid,
                workflow_bytes=workflow,
                options=SchedulerOptions(
                    poll_interval=0.01, checkpoint_callback=park, stage_approval_callback=park
                ),
            )
        )
        await ready.wait()
        while store.get_run_status(rid) != RunStatus.WAITING_FOR_USER:
            await asyncio.sleep(0)
        before = store.get_run_state(rid)
        assert before and before.owner_pid
        assert len(before.decisions) == (1 if stage_gate else 2)
        plan = plan_reset(store, registry, rid, ["a"])

        def reset() -> None:
            with claim_reset(store, registry, rid, ["a"], plan.plan_id):
                assert store.get_run_status(rid) == RunStatus.WAITING_FOR_USER

        if duplicate:
            child_id = await asyncio.to_thread(store.duplicate_run, rid)
            child = store.get_run_state(child_id)
            assert child and len(child.decisions) == len(before.decisions) + 1
            assert child.parent_run_id == rid
        else:
            await asyncio.to_thread(reset)
        assert (await task).status == RunStatus.WAITING_FOR_USER
        after = store.get_run_state(rid)
        assert after and after.owner_pid is None
        assert after.decisions == before.decisions
        assert after.checkpoints == before.checkpoints and after.stage_gates == before.stage_gates
        assert len(executor.executions) == 2

    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_schema_four_and_stale_release(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = _create(store, RunStatus.FAILED)
    with sqlite3.connect(store.db_path) as conn:
        for column in ("owner_kind", "owner_token", "handoff_pid", "handoff_token"):
            conn.execute(f"ALTER TABLE runs DROP COLUMN {column}")
        conn.execute("PRAGMA user_version=4")
    migrated = RunStore(tmp_path)
    first = migrated.claim_run(rid, "reset")
    migrated.release_ownership(rid, first)
    second = migrated.claim_run(rid, "resume")
    migrated.release_ownership(rid, first)
    with pytest.raises(RunOwnershipError):
        migrated.claim_run(rid, "reset")
    migrated.release_ownership(rid, second)


def _racing_cli(root: Path, rid: str, start: Barrier, finish: Event, report: Connection) -> None:
    import os

    from click.testing import CliRunner
    from plynx.cli import main

    os.chdir(root)
    acquire = RunStore.claim_run

    def at_barrier(
        self: RunStore, run_id: str, operation: Literal["reset", "resume", "auto_resume"]
    ) -> str:
        start.wait(timeout=15)
        try:
            token = acquire(self, run_id, operation)
        except RunOwnershipError:
            report.send(False)
            raise
        report.send(True)
        assert finish.wait(timeout=15)
        return token

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RunStore, "claim_run", at_barrier)
        result = CliRunner().invoke(main, ["resume", rid, "--non-interactive"])
        report.send(result.exit_code)


def test_simultaneous_process_claims_have_one_winner(tmp_path: Path) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    rid = _create(store, RunStatus.FAILED)
    plan = plan_reset(store, registry, rid, ["a"])
    before, files = _evidence(store, rid)
    assert before is not None
    ctx = multiprocessing.get_context("spawn")
    start, finish = ctx.Barrier(2), ctx.Event()
    receive, send = ctx.Pipe(duplex=False)
    cli = ctx.Process(target=_racing_cli, args=(tmp_path, rid, start, finish, send))
    cli.start()
    send.close()
    try:
        start.wait(timeout=15)
        try:
            with claim_reset(store, registry, rid, ["a"], plan.plan_id):
                assert receive.poll(15) and receive.recv() is False
                cli_won = False
        except RunOwnershipError:
            assert receive.poll(15) and receive.recv() is True
            cli_won = True
        observed, current_files = _evidence(store, rid)
        assert observed and current_files == files
        assert observed.model_dump(exclude={"owner_pid"}) == before.model_dump(
            exclude={"owner_pid"}
        )
        finish.set()
        assert receive.poll(15) and receive.recv() == (0 if cli_won else 1)
    finally:
        finish.set()
        cli.join(timeout=15)
        if cli.is_alive():
            cli.terminate()
            cli.join()
        receive.close()
    assert cli.exitcode == 0


def test_dead_reset_releases_claim_without_canceling_forms(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = _create(store, RunStatus.WAITING_FOR_USER)
    checkpoint = store.create_checkpoint(rid, "b", "cp_0", "Ready?", options=["yes"])
    store.claim_run(rid, "reset")
    assert store.reconcile_dead_owners(is_alive=lambda _: False) == []
    state = store.get_run_state(rid)
    assert state and state.owner_pid is None and state.status == RunStatus.WAITING_FOR_USER
    assert state.checkpoints == [checkpoint]
    assert store.answer_checkpoint(rid, "b", "cp_0", "yes", occurrence_id=checkpoint.occurrence_id)


def test_claim_run_handoff_timeout_clears_reservation(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = _create(store, RunStatus.WAITING_FOR_USER)
    owner_token = "live-scheduler-token"
    with store._connect() as conn:
        conn.execute(
            "UPDATE runs SET owner_pid=?, owner_token=?, owner_kind='scheduler' WHERE id=?",
            (os.getpid(), owner_token, rid),
        )
    with pytest.raises(RunOwnershipError, match="Timed out waiting"):
        store.claim_run(rid, "reset", handoff_timeout=0.1)
    assert not store.handoff_requested(rid)


def test_cancel_during_handoff_yields_waiting_run_cleanly(tmp_path: Path) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path), registry)
    cancel_event = asyncio.Event()

    async def exercise() -> None:
        wf = parse_workflow_yaml(
            b"nodes:\n  pick: {op: 'standard_io/interactive:AskChoice', inputs: {options_csv: 'a,b'}}\n"
        )
        run_task = asyncio.create_task(
            scheduler.run(
                wf,
                workflow_path="flow.yaml",
                options=SchedulerOptions(cancel_event=cancel_event, poll_interval=0.01),
            )
        )
        run_id = ""
        for _ in range(400):
            runs = store.list_runs()
            if runs and runs[0].status == RunStatus.WAITING_FOR_USER:
                run_id = runs[0].id
                break
            await asyncio.sleep(0.01)
        assert run_id

        with store._connect() as conn:
            conn.execute(
                "UPDATE runs SET handoff_token='pending-handoff', handoff_pid=? WHERE id=?",
                (os.getpid(), run_id),
            )
        cancel_event.set()
        final = await run_task
        assert final.status == RunStatus.WAITING_FOR_USER
        assert final.error is None

    asyncio.run(exercise())


def test_task_cancellation_preserves_waiting_run_and_marks_running_nodes_failed(
    tmp_path: Path,
) -> None:
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path), registry)

    async def cancel_waiting() -> None:
        wf = parse_workflow_yaml(
            b"nodes:\n  pick: {op: 'standard_io/interactive:AskChoice', inputs: {options_csv: 'a,b'}}\n"
        )
        task = asyncio.create_task(
            scheduler.run(
                wf, workflow_path="flow.yaml", options=SchedulerOptions(poll_interval=0.01)
            )
        )
        run_id = ""
        for _ in range(400):
            runs = store.list_runs()
            if runs and runs[0].status == RunStatus.WAITING_FOR_USER:
                run_id = runs[0].id
                break
            await asyncio.sleep(0.01)
        assert run_id

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        state = store.get_run_state(run_id)
        assert state is not None
        assert state.status == RunStatus.WAITING_FOR_USER
        assert state.error is None
        assert state.owner_pid is None

    asyncio.run(cancel_waiting())

    # Cancelling while RUNNING marks both the run and active node FAILED (engine_died).
    rid = _create(store, RunStatus.FAILED)
    token = store.claim_run(rid, "resume")
    store.begin_resume(rid, token)
    store.update_node_status(rid, "a", NodeStatus.RUNNING, attempt=1)
    store.release_ownership(rid, token)
    failed = store.get_run_state(rid)
    assert failed is not None
    assert failed.status == RunStatus.FAILED
    assert failed.error == "engine_died"
    assert failed.nodes["a"].status == NodeStatus.FAILED
    assert failed.nodes["a"].error == "engine_died"
