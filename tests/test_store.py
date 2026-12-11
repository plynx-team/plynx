"""Tests for ``plynx.store`` (``RunStore``, run directories, and ``EventLog``)."""

from __future__ import annotations

import json
import multiprocessing
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from plynx.api_models import NodeStatus, RunStatus, StageGateStatus
from plynx.store import (
    AmbiguousRunIdError,
    EventLog,
    RunNotFoundError,
    RunStore,
    StoreVersionError,
)


def _event_writer_worker(events_path_str: str, run_id: str, node_id: str, count: int) -> list[int]:
    """Child process target that appends ``count`` events to ``EventLog``."""
    log = EventLog(Path(events_path_str))
    seqs: list[int] = []
    for i in range(count):
        ev = log.append(
            "node_status",
            {
                "run_id": run_id,
                "node_id": node_id,
                "status": "RUNNING",
                "cache_hit": False,
                "attempt": i + 1,
            },
        )
        assert ev.seq is not None
        seqs.append(ev.seq)
    return seqs


def _wal_node_updater_worker(workspace_str: str, run_id: str, node_ids: list[str]) -> bool:
    """Child process target that updates node statuses while another process accesses WAL DB."""
    store = RunStore(Path(workspace_str))
    for nid in node_ids:
        store.update_node_status(
            run_id,
            nid,
            NodeStatus.RUNNING,
            attempt=1,
            started_at=10.0,
        )
        state = store.get_run_state(run_id)
        assert state is not None
        store.update_node_status(
            run_id,
            nid,
            NodeStatus.SUCCESS,
            attempt=1,
            exit_code=0,
            finished_at=20.0,
        )
    return True


def _checkpoint_answer_worker(workspace_str: str, run_id: str, answer: str) -> tuple[str, bool]:
    """Child process target that attempts to answer a checkpoint."""
    store = RunStore(Path(workspace_str))
    won = store.answer_checkpoint(run_id, "pick", "cp_0", answer)
    return (answer, won)


def test_run_store_creates_directory_and_rows(tmp_path: Path) -> None:
    """create_run builds the run directory tree, snapshots, manifest, and SQLite rows."""
    store = RunStore(tmp_path)
    wf_bytes = b"version: 1\nname: demo\nnodes:\n  pick:\n    op: standard_io/demo:AskFooOrWoo\n"
    layout_bytes = b'{"schema": 1, "nodes": {}, "viewport": {"x": 0, "y": 0, "zoom": 1}}\n'

    run_id = store.create_run(
        workflow_path="workflows/demo.yaml",
        workflow_bytes=wf_bytes,
        node_ids=["pick", "echo"],
        run_inputs={"pick.prompt": "foo or woo?"},
        layout_bytes=layout_bytes,
        run_id="20261116_201500_a1b2c3",
        created_at=1731800000.0,
    )
    assert run_id == "20261116_201500_a1b2c3"

    rdir = store.run_dir(run_id)
    assert (rdir / "logs").is_dir()
    assert (rdir / "nodes" / "pick" / "inputs").is_dir()
    assert (rdir / "nodes" / "pick" / "workdir").is_dir()
    assert (rdir / "nodes" / "echo" / "inputs").is_dir()
    assert (rdir / "nodes" / "echo" / "workdir").is_dir()
    assert (rdir / "workflow.snapshot.yaml").read_bytes() == wf_bytes
    assert (rdir / "layout.snapshot.json").read_bytes() == layout_bytes
    assert (rdir / "events.jsonl").is_file()

    manifest = json.loads((rdir / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == 1
    assert manifest["run_id"] == run_id
    assert manifest["workflow_path"] == "workflows/demo.yaml"
    assert manifest["run_inputs"] == {"pick.prompt": "foo or woo?"}

    state = store.get_run_state(run_id)
    assert state is not None
    assert state.id == run_id
    assert state.status == RunStatus.RUNNING
    assert set(state.nodes.keys()) == {"pick", "echo"}
    assert state.nodes["pick"].status == NodeStatus.PENDING
    assert state.nodes["echo"].status == NodeStatus.PENDING


def test_unknown_schema_version_fails_with_delete_instruction(tmp_path: Path) -> None:
    """An unknown PRAGMA user_version stops with 'delete `.plynx/plynx.db`'."""
    db_path = tmp_path / ".plynx" / "plynx.db"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA user_version = 99;")
    conn.close()

    with pytest.raises(StoreVersionError, match=r"delete `\.plynx/plynx\.db`"):
        RunStore(tmp_path)


def test_first_answer_wins(tmp_path: Path) -> None:
    """Only the first answer to a checkpoint succeeds; subsequent answers return False."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/foo_or_woo.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=["pick"],
    )
    store.create_checkpoint(
        run_id,
        "pick",
        "cp_0",
        "foo or woo?",
        options=["foo", "woo"],
        allow_freeform=False,
    )

    assert store.answer_checkpoint(run_id, "pick", "cp_0", "foo") is True
    assert store.answer_checkpoint(run_id, "pick", "cp_0", "woo") is False

    cp = store.get_checkpoint(run_id, "pick", "cp_0")
    assert cp is not None
    assert cp.answer == "foo"
    assert cp.answered_at is not None


def test_first_answer_wins_across_two_processes(tmp_path: Path) -> None:
    """Two processes racing to answer the same checkpoint result in exactly one winner."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/foo_or_woo.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=["pick"],
    )
    store.create_checkpoint(
        run_id,
        "pick",
        "cp_0",
        "foo or woo?",
        options=["foo", "woo"],
    )

    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(processes=2) as pool:
        r1 = pool.apply_async(_checkpoint_answer_worker, (str(tmp_path), run_id, "foo"))
        r2 = pool.apply_async(_checkpoint_answer_worker, (str(tmp_path), run_id, "woo"))
        outcomes = [r1.get(timeout=15), r2.get(timeout=15)]

    winners = [ans for ans, won in outcomes if won]
    losers = [ans for ans, won in outcomes if not won]
    assert len(winners) == 1
    assert len(losers) == 1

    cp = store.get_checkpoint(run_id, "pick", "cp_0")
    assert cp is not None
    assert cp.answer == winners[0]


def test_event_log_seq_ordering_under_two_writers(tmp_path: Path) -> None:
    """Two writer processes appending concurrently produce strictly ordered seq 1..2N."""
    events_path = tmp_path / "events.jsonl"
    per_worker = 25
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(processes=2) as pool:
        res_a = pool.apply_async(
            _event_writer_worker,
            (str(events_path), "run_1", "node_a", per_worker),
        )
        res_b = pool.apply_async(
            _event_writer_worker,
            (str(events_path), "run_1", "node_b", per_worker),
        )
        seqs_a = res_a.get(timeout=20)
        seqs_b = res_b.get(timeout=20)

    total = per_worker * 2
    assert sorted(seqs_a + seqs_b) == list(range(1, total + 1))

    log = EventLog(events_path)
    all_events = log.read_after(0)
    assert len(all_events) == total
    assert [ev.seq for ev in all_events] == list(range(1, total + 1))

    later_events = log.read_after(per_worker)
    assert [ev.seq for ev in later_events] == list(range(per_worker + 1, total + 1))


def test_wal_access_from_two_processes(tmp_path: Path) -> None:
    """Two processes concurrently reading and writing to the WAL SQLite store succeed."""
    store = RunStore(tmp_path)
    nodes_a = [f"a_{i}" for i in range(10)]
    nodes_b = [f"b_{i}" for i in range(10)]
    run_id = store.create_run(
        workflow_path="workflows/foo_or_woo.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=nodes_a + nodes_b,
    )

    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(processes=2) as pool:
        p1 = pool.apply_async(_wal_node_updater_worker, (str(tmp_path), run_id, nodes_a))
        p2 = pool.apply_async(_wal_node_updater_worker, (str(tmp_path), run_id, nodes_b))
        assert p1.get(timeout=20) is True
        assert p2.get(timeout=20) is True

    state = store.get_run_state(run_id)
    assert state is not None
    for nid in nodes_a + nodes_b:
        assert state.nodes[nid].status == NodeStatus.SUCCESS
        assert state.nodes[nid].exit_code == 0


def _run_inputs_updater_worker(workspace_str: str, run_id: str, prefix: str, count: int) -> bool:
    """Child process target that merges disjoint keys into run_inputs concurrently."""
    store = RunStore(Path(workspace_str))
    for i in range(count):
        store.update_run_inputs(run_id, {f"{prefix}_{i}": i})
    return True


def test_event_log_recovers_after_killed_writer(tmp_path: Path) -> None:
    """If a writer is killed with SIGKILL while holding the lock, the next writer recovers cleanly."""
    events_path = tmp_path / "events.jsonl"
    lock_path = tmp_path / "events.jsonl.lock"
    ready_file = tmp_path / "lock_ready.txt"

    holder_code = f"""
import time
from pathlib import Path
from plynx.store.event_log import _file_lock

with _file_lock(Path({str(lock_path)!r})):
    Path({str(ready_file)!r}).write_text("locked", encoding="utf-8")
    time.sleep(30)
"""
    proc = subprocess.Popen([sys.executable, "-c", holder_code])
    try:
        deadline = time.monotonic() + 10.0
        while not ready_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready_file.is_file(), "Lock holder subprocess did not acquire lock in time"

        # Abruptly SIGKILL the writer while it holds the lock.
        proc.kill()
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    log = EventLog(events_path)
    ev1 = log.append("run_status", {"run_id": "r1", "status": "RUNNING"})
    ev2 = log.append("run_status", {"run_id": "r1", "status": "SUCCESS"})
    assert ev1.seq == 1
    assert ev2.seq == 2


def test_update_run_inputs_concurrent_processes(tmp_path: Path) -> None:
    """Concurrent update_run_inputs calls preserve all updates via BEGIN IMMEDIATE."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/test.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=[],
    )
    per_worker = 15
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(processes=2) as pool:
        r1 = pool.apply_async(_run_inputs_updater_worker, (str(tmp_path), run_id, "a", per_worker))
        r2 = pool.apply_async(_run_inputs_updater_worker, (str(tmp_path), run_id, "b", per_worker))
        assert r1.get(timeout=20) is True
        assert r2.get(timeout=20) is True

    state = store.get_run_state(run_id)
    assert state is not None
    expected = {f"a_{i}": i for i in range(per_worker)} | {f"b_{i}": i for i in range(per_worker)}
    assert state.run_inputs == expected


def test_stage_gates_and_prefix_resolution(tmp_path: Path) -> None:
    """Stage gates transition WAITING -> APPROVED and prefix resolution handles ambiguity."""
    store = RunStore(tmp_path)
    r1 = store.create_run(
        workflow_path="workflows/a.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=["n1"],
        run_id="20261116_201500_aaaaaa",
    )
    r2 = store.create_run(
        workflow_path="workflows/b.yaml",
        workflow_bytes=b"version: 1\n",
        node_ids=["n1"],
        run_id="20261116_201500_bbbbbb",
    )

    gate = store.create_stage_gate(r1, "ask")
    assert (
        store.approve_stage_gate(r1, "ask", kind=gate.kind, occurrence_id=gate.occurrence_id)
        is True
    )
    assert (
        store.approve_stage_gate(r1, "ask", kind=gate.kind, occurrence_id=gate.occurrence_id)
        is True
    )
    state = store.get_run_state(r1)
    assert state is not None
    assert state.stage_gates["ask"].status == StageGateStatus.APPROVED

    assert store.resolve_run_id("20261116_201500_aaa") == r1
    assert store.resolve_run_id("20261116_201500_bbb") == r2
    with pytest.raises(AmbiguousRunIdError):
        store.resolve_run_id("20261116_201500_")
    with pytest.raises(RunNotFoundError):
        store.resolve_run_id("nonexistent")


def test_v2_gate_migration_preserves_wait_and_issues_stable_id(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = store.create_run(workflow_path="w.yaml", workflow_bytes=b"x", node_ids=[])
    # Recreate the old stage-only primary key (before support for a second gate kind).
    with sqlite3.connect(store.db_path) as conn:
        conn.executescript("""
            DROP TABLE decisions;
            ALTER TABLE checkpoints DROP COLUMN occurrence_id;
            ALTER TABLE runs DROP COLUMN launch_hash;
            DROP TABLE stage_gates;
            CREATE TABLE stage_gates (
                run_id TEXT, stage_id TEXT, status TEXT, created_at REAL, decided_at REAL,
                PRIMARY KEY (run_id, stage_id)
            );
            ALTER TABLE runs DROP COLUMN input_sources_json;
            ALTER TABLE runs DROP COLUMN input_review_mode;
            PRAGMA user_version = 2;
        """)
        conn.execute("INSERT INTO stage_gates VALUES (?, 'first', 'WAITING', 1.0, NULL)", (run_id,))
    migrated = RunStore(tmp_path)
    state = migrated.get_run_state(run_id)
    assert state is not None and state.input_review_mode == "missing" and state.input_sources == {}
    gate = state.stage_gates["first"]
    assert gate.occurrence_id and gate.kind.value == "approval"
    assert RunStore(tmp_path).get_stage_gate(run_id, "first") == gate
    assert migrated.approve_stage_gate(
        run_id, "first", kind=gate.kind, occurrence_id=gate.occurrence_id
    )


def test_v3_history_migration_orders_existing_requests_and_marks_gaps(tmp_path: Path) -> None:
    from plynx.api_models import StageGateKind

    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml",
        workflow_bytes=b"version: 1\nnodes:\n  n: {op: 'standard_io/text:Concat'}\n",
        node_ids=["n"],
    )
    store.create_checkpoint(rid, "n", "cp_0", "Earlier?", created_at=1)
    assert store.answer_checkpoint(rid, "n", "cp_0", "yes", answered_at=3)
    gate = store.create_stage_gate(rid, "main", kind=StageGateKind.INPUT, created_at=2)
    assert store.approve_stage_gate(rid, "main", kind=gate.kind, occurrence_id=gate.occurrence_id)
    store.create_stage_gate(rid, "main", created_at=4)
    with sqlite3.connect(store.db_path) as conn:
        conn.executescript("""
            DROP TABLE decisions;
            ALTER TABLE checkpoints DROP COLUMN occurrence_id;
            ALTER TABLE runs DROP COLUMN launch_hash;
            PRAGMA user_version = 3;
        """)
    for _ in range(2):
        migrated = RunStore(tmp_path).get_run_state(rid)
        assert migrated is not None
        history = migrated.decisions
        assert [(d.sequence, d.kind, d.outcome) for d in history] == [
            (1, "checkpoint", "answered"),
            (2, "input", "answered"),
            (3, "approval", "open"),
        ]
        assert all(d.historical_detail == "partial" for d in history)
        assert (history[0].answer, history[0].stage_id, history[0].decided_at) == ("yes", "main", 3)
        assert history[1].occurrence_id == gate.occurrence_id and history[1].answer is None
        assert migrated.stage_gates["main"].kind == "approval"


def test_checkpoint_draft_cannot_answer_after_cancel_resume_or_supersession(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = store.create_run(workflow_path="w.yaml", workflow_bytes=b"x", node_ids=["n"])
    old = store.create_checkpoint(rid, "n", "cp_0", "Pick?", options=["yes", "no"])
    store.request_cancel(rid)
    assert not store.answer_checkpoint(rid, "n", "cp_0", "yes", occurrence_id=old.occurrence_id)
    store.update_run_status(rid, RunStatus.CANCELED)
    token = store.claim_run(rid, "resume")
    reopened = store.begin_resume(rid, token)
    fresh = reopened.checkpoints[0]
    assert fresh.checkpoint_id == old.checkpoint_id and fresh.occurrence_id != old.occurrence_id
    assert [d.outcome for d in reopened.decisions] == ["canceled", "open"]
    assert not store.answer_checkpoint(rid, "n", "cp_0", "yes")
    assert not store.answer_checkpoint(rid, "n", "cp_0", "yes", occurrence_id=old.occurrence_id)
    assert not store.answer_checkpoint(
        rid, "n", "cp_0", "invalid", occurrence_id=fresh.occurrence_id
    )
    store.update_workflow_snapshot(rid, b"version: 1\n", superseded_nodes=["n"])
    assert not store.answer_checkpoint(rid, "n", "cp_0", "yes", occurrence_id=fresh.occurrence_id)
    final = store.get_run_state(rid)
    assert final and not final.checkpoints
    assert [d.outcome for d in final.decisions] == ["canceled", "superseded"]


def test_submitted_file_has_no_consumed_digest_before_execution(tmp_path: Path) -> None:
    from plynx.cas import BlobStore
    from plynx.store.recorded_ports import recorded_ports

    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="w.yaml",
        workflow_bytes=b"x",
        node_ids=["n"],
        run_inputs={"n.path": "upload.txt"},
        input_sources={"n.path": "cli"},
    )
    state = store.get_run_state(rid)
    assert state
    [port] = recorded_ports(state, store.run_dir(rid), BlobStore.from_workspace(tmp_path))
    assert (port.port, port.status, port.value) == ("path", "submitted", "upload.txt")
