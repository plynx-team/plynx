"""SQLite state store and run directory creation (PROTOCOL.md sections 7 & 8)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel

from plynx import __version__
from plynx._files import atomic_write_bytes as atomic_write_bytes
from plynx._files import atomic_write_text as atomic_write_text
from plynx.api_models import (
    CheckpointQuestionState,
    CheckpointState,
    DecisionOccurrence,
    GraphPatchModel,
    InputReviewMode,
    InputSource,
    NodeRunState,
    NodeStatus,
    NodeStatusData,
    RunState,
    RunStatus,
    RunStatusData,
    RunSummary,
    StageFields,
    StageGateKind,
    StageGateState,
    StageGateStatus,
    StageInputField,
    is_batch_checkpoint,
)
from plynx.config import load_workspace_config
from plynx.store import decisions, duplication, node_reset, saved_items
from plynx.store.event_log import EventLog
from plynx.workflow.models import (
    Workflow,
    extract_validator_stage_id,
    load_workflow,
    parse_workflow_yaml,
)

USER_VERSION: Final[int] = 9
PLYNX_VERSION: Final[str] = __version__
_IDLE_OPERATIONS = ("reset", "duplicate", "rename")


class PatchApplication(BaseModel):
    """Write-ahead record for one validated patch, until its history receipt is committed."""

    node_id: str
    stage_id: str
    occurrence_id: str
    source: str
    reason: str
    before_sha256: str
    snapshot: str
    superseded: list[str]
    added: list[str]
    reset_nodes: list[str]
    handled: list[str]
    next_turn: int
    next_checkpoint: int
    attempt: int
    cache_key: str
    warnings: list[str]
    started_at: float
    finished_at: float


STAGE_GATES_SQL: Final[str] = """
CREATE TABLE stage_gates (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, stage_id TEXT NOT NULL,
  occurrence_id TEXT NOT NULL, fields_json TEXT NOT NULL DEFAULT '[]',
  kind TEXT NOT NULL DEFAULT 'approval' CHECK (kind IN ('input','approval')),
  status TEXT NOT NULL CHECK (status IN ('WAITING','APPROVED')),
  created_at REAL NOT NULL, decided_at REAL, PRIMARY KEY (run_id, stage_id, kind)
);
"""

SCHEMA_SQL: Final[str] = (
    """
CREATE TABLE runs (
  id TEXT PRIMARY KEY, parent_run_id TEXT, duplicating_child_id TEXT, workflow_path TEXT NOT NULL, workflow_sha256 TEXT NOT NULL,
  status TEXT NOT NULL, title TEXT, run_inputs_json TEXT NOT NULL DEFAULT '{}',
  input_review_mode TEXT NOT NULL DEFAULT 'missing', input_sources_json TEXT NOT NULL DEFAULT '{}',
  launch_hash TEXT, owner_pid INTEGER, owner_token TEXT, owner_kind TEXT, handoff_token TEXT, handoff_pid INTEGER,
  cancel_requested INTEGER NOT NULL DEFAULT 0, pinned INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL, error TEXT
);
CREATE TABLE node_runs (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, node_id TEXT NOT NULL,
  status TEXT NOT NULL, cache_hit INTEGER NOT NULL DEFAULT 0, cache_key TEXT,
  attempt INTEGER NOT NULL DEFAULT 0, exit_code INTEGER, error TEXT,
  bypass_cache INTEGER NOT NULL DEFAULT 0, warnings_json TEXT,
  started_at REAL, finished_at REAL, PRIMARY KEY (run_id, node_id)
);
CREATE TABLE checkpoints (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, node_id TEXT NOT NULL,
  checkpoint_id TEXT NOT NULL, occurrence_id TEXT NOT NULL, question TEXT NOT NULL, options_json TEXT,
  allow_freeform INTEGER NOT NULL DEFAULT 0,
  questions_json TEXT, typed_json TEXT,
  answer TEXT, created_at REAL NOT NULL, answered_at REAL,
  PRIMARY KEY (run_id, node_id, checkpoint_id)
);
"""
    + decisions.DECISIONS_SQL
    + ";"
    + node_reset.FIELDS_SQL
    + ";"
    + STAGE_GATES_SQL
    + """
CREATE UNIQUE INDEX idx_gate_occurrence ON stage_gates (occurrence_id);
CREATE TABLE cache_index (
  cache_key TEXT PRIMARY KEY, result_json TEXT NOT NULL,
  created_at REAL NOT NULL, last_accessed_at REAL NOT NULL
);
"""
)


def _upgrade_store(conn: sqlite3.Connection, runs_dir: Path) -> None:
    def columns(table: str) -> set[str]:
        return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})")}

    if "questions_json" not in columns("checkpoints"):
        conn.execute("ALTER TABLE checkpoints ADD COLUMN questions_json TEXT")
    if "warnings_json" not in columns("node_runs"):
        conn.execute("ALTER TABLE node_runs ADD COLUMN warnings_json TEXT")
    if "input_review_mode" not in columns("runs"):
        conn.execute(
            "ALTER TABLE runs ADD COLUMN input_review_mode TEXT NOT NULL DEFAULT 'missing'"
        )
        conn.execute("ALTER TABLE runs ADD COLUMN input_sources_json TEXT NOT NULL DEFAULT '{}'")
    gate_columns = columns("stage_gates")
    if "occurrence_id" not in gate_columns:
        # Rebuild the original two-column primary key so both gate kinds can coexist.
        kind = "kind" if "kind" in gate_columns else "'approval'"
        conn.execute("ALTER TABLE stage_gates RENAME TO old_stage_gates")
        conn.execute(STAGE_GATES_SQL)
        conn.execute(f"""
            INSERT INTO stage_gates (run_id, stage_id, kind, status, created_at, decided_at, occurrence_id)
            SELECT run_id, stage_id, {kind}, status, created_at, decided_at, lower(hex(randomblob(16)))
            FROM old_stage_gates
        """)
        conn.execute("DROP TABLE old_stage_gates")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_gate_occurrence ON stage_gates (occurrence_id)"
    )

    conn.execute("ALTER TABLE runs ADD COLUMN launch_hash TEXT")
    conn.execute("ALTER TABLE checkpoints ADD COLUMN occurrence_id TEXT")
    conn.execute("UPDATE checkpoints SET occurrence_id=node_id || '.' || checkpoint_id")
    conn.execute(decisions.DECISIONS_SQL)
    # Old tables have no shared arrival counter. Reconstruct a stable chronological order.
    for run in conn.execute("SELECT * FROM runs"):
        rid = run["id"]

        try:
            snapshot = load_workflow(runs_dir / rid / "workflow.snapshot.yaml")
        except (OSError, ValueError):
            snapshot = None
        values = json.loads(run["run_inputs_json"])
        sources = json.loads(run["input_sources_json"])
        requests = [
            decisions.checkpoint_request(_row_to_checkpoint(row), None)
            for row in conn.execute("SELECT * FROM checkpoints WHERE run_id=?", (rid,))
        ]
        requests.extend(
            decisions.gate_request(_row_to_gate(row), None)
            for row in conn.execute("SELECT * FROM stage_gates WHERE run_id=?", (rid,))
        )
        for request in sorted(requests, key=lambda r: (r.created_at, r.kind, r.occurrence_id)):
            if request.node_id and snapshot:
                node = snapshot.nodes.get(request.node_id)
                request.stage_id = (
                    node.stage if node else extract_validator_stage_id(request.node_id)
                )
            elif snapshot and request.stage_id in snapshot.stages:
                stage = snapshot.stages[str(request.stage_id)]
                request.label = stage.title or request.stage_id
            if request.kind == "input" and request.outcome == "answered" and request.fields:
                keys = {field.ref[1:] for field in request.fields}
                request.answer = {k: v for k, v in values.items() if k in keys}
                request.input_sources = {k: v for k, v in sources.items() if k in keys}
            request.historical_detail = "partial"
            if request.outcome == "open" and (
                run["status"] == "CANCELED" or run["cancel_requested"]
            ):
                request.outcome = "canceled"
                request.decided_at = run["finished_at"]
            decisions.record(conn, rid, request)


class StoreError(RuntimeError):
    """Base error raised by ``RunStore``."""


class StageOccurrenceConflict(StoreError):
    """A stage launch form was already submitted."""


class StoreVersionError(StoreError):
    """Raised when ``.plynx/plynx.db`` has an unknown ``PRAGMA user_version``."""


class RunNotFoundError(StoreError):
    """Raised when a run ID or prefix does not match any run."""


class RunOwnershipError(StoreError):
    """The run cannot be claimed for the requested operation."""


class AmbiguousRunIdError(StoreError):
    """Raised when a run ID prefix matches multiple runs."""

    def __init__(self, prefix: str, candidates: list[str]) -> None:
        self.prefix = prefix
        self.candidates = candidates
        joined = ", ".join(candidates)
        super().__init__(f"Ambiguous run ID prefix {prefix!r}: matches {joined}")


def generate_run_id(now: float | None = None) -> str:
    """Generate a UTC run ID matching ``YYYYMMDD_HHMMSS_<6 hex>``."""
    ts = time.time() if now is None else now
    dt = datetime.fromtimestamp(ts, tz=UTC)
    return f"{dt.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"


class RunStore:
    """SQLite state store and run directory manager for a PLynx workspace."""

    def __init__(self, workspace_root: Path, db_path: Path | None = None) -> None:
        self.workspace_root = workspace_root.resolve()
        self.plynx_dir = self.workspace_root / ".plynx"
        if db_path is not None:
            self.db_path = db_path.resolve()
        else:
            cfg = load_workspace_config(self.workspace_root)
            self.db_path = (self.workspace_root / cfg.db).resolve()
        self.runs_dir = self.plynx_dir / "runs"
        self._ensure_initialized()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
        finally:
            conn.close()

    def _ensure_initialized(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            if conn.execute("PRAGMA user_version").fetchone()[0] == USER_VERSION:
                return
            # Initialization and migration must recheck the version under the write lock.
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute("PRAGMA user_version;").fetchone()
                version = int(row[0]) if row is not None else 0
                if version == 0:
                    tables = conn.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                    ).fetchall()
                    if tables:
                        raise StoreVersionError(
                            "Unknown database version 0: delete `.plynx/plynx.db`"
                        )
                    for stmt in SCHEMA_SQL.strip().split(";"):
                        cleaned = stmt.strip()
                        if cleaned:
                            conn.execute(cleaned)
                    conn.execute(f"PRAGMA user_version = {USER_VERSION};")
                elif version not in (1, 2, 3, 4, 5, 6, 7, 8, USER_VERSION):
                    raise StoreVersionError(
                        f"Unknown database version {version}: delete `.plynx/plynx.db`"
                    )
                elif version < USER_VERSION:
                    if "typed_json" not in {
                        r["name"] for r in conn.execute("PRAGMA table_info(checkpoints)")
                    }:
                        conn.execute("ALTER TABLE checkpoints ADD COLUMN typed_json TEXT")
                    if version < 4:
                        _upgrade_store(conn, self.runs_dir)
                    columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
                    for name, sql_type in (
                        ("parent_run_id", "TEXT"),
                        ("duplicating_child_id", "TEXT"),
                        ("owner_token", "TEXT"),
                        ("owner_kind", "TEXT"),
                        ("handoff_token", "TEXT"),
                        ("handoff_pid", "INTEGER"),
                        ("title", "TEXT"),
                    ):
                        if name not in columns:
                            conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {sql_type}")
                    node_columns = {r["name"] for r in conn.execute("PRAGMA table_info(node_runs)")}
                    if "bypass_cache" not in node_columns:
                        conn.execute(
                            "ALTER TABLE node_runs ADD COLUMN bypass_cache INTEGER NOT NULL DEFAULT 0"
                        )
                    conn.execute(node_reset.FIELDS_SQL)
                    conn.execute(f"PRAGMA user_version = {USER_VERSION}")
                conn.execute("COMMIT;")
            except BaseException:
                conn.execute("ROLLBACK;")
                raise

    def run_dir(self, run_id: str) -> Path:
        """Return the directory path `.plynx/runs/<run_id>`."""
        return self.runs_dir / run_id

    def node_dir(self, run_id: str, node_id: str) -> Path:
        """Return the node directory path `.plynx/runs/<run_id>/nodes/<node_id>`."""
        return self.run_dir(run_id) / "nodes" / node_id

    def items_dir(self, items_hash: str) -> Path:
        """Return the shared folder of saved items `.plynx/cache/items/<items_hash>`."""
        return self.plynx_dir / "cache" / "items" / items_hash

    def items_owner_token(self, run_id: str, node_id: str, items_hash: str) -> str | None:
        """Return the owner that this node can replace. See ``saved_items.owner_token``."""
        with self._connect() as conn:
            return saved_items.owner_token(conn, self.items_dir(items_hash), run_id, node_id)

    def take_items(self, run_id: str, node_id: str, items_hash: str, destination: Path) -> None:
        """Move a shared folder of saved items out of use, unless another node uses it."""
        with self._connect() as conn:
            saved_items.take_folder(conn, self.items_dir(items_hash), destination, run_id, node_id)

    def event_log(self, run_id: str) -> EventLog:
        """Return the ``EventLog`` for ``run_id``."""
        return EventLog(self.run_dir(run_id) / "events.jsonl")

    def create_run(
        self,
        *,
        workflow_path: str,
        workflow_bytes: bytes,
        node_ids: Sequence[str],
        run_inputs: Mapping[str, Any] | None = None,
        input_review_mode: InputReviewMode = "missing",
        input_sources: Mapping[str, InputSource] | None = None,
        reviewed_stage: StageFields | None = None,
        stage_label: str | None = None,
        launch_hash: str | None = None,
        occurrence_id: str | None = None,
        owner_pid: int | None = None,
        owner_token: str | None = None,
        run_id: str | None = None,
        layout_bytes: bytes | None = None,
        created_at: float | None = None,
        status: RunStatus = RunStatus.RUNNING,
        title: str | None = None,
    ) -> str:
        """Create a run directory on disk and insert initial ``runs`` and ``node_runs`` rows."""
        resolved_run_id = run_id or generate_run_id(created_at)
        now = time.time() if created_at is None else created_at
        pid = os.getpid() if owner_token else owner_pid
        workflow_sha256 = hashlib.sha256(workflow_bytes).hexdigest()
        inputs_dict = dict(run_inputs) if run_inputs is not None else {}
        inputs_json = json.dumps(inputs_dict, ensure_ascii=False, sort_keys=True)

        started_at = now if status == RunStatus.RUNNING else None
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if conn.execute(
                    "SELECT 1 FROM runs WHERE duplicating_child_id=?", (resolved_run_id,)
                ).fetchone():
                    raise StoreError(f"Run ID {resolved_run_id!r} is reserved for duplication")
                conn.execute(
                    """
                    INSERT INTO runs (
                      id, workflow_path, workflow_sha256, status, title, run_inputs_json,
                      input_review_mode, input_sources_json, owner_pid, owner_token, owner_kind, cancel_requested, pinned, created_at, started_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                    """,
                    (
                        resolved_run_id,
                        workflow_path,
                        workflow_sha256,
                        status.value,
                        title,
                        inputs_json,
                        input_review_mode,
                        json.dumps(input_sources or {}),
                        pid,
                        owner_token,
                        "scheduler" if owner_token else None,
                        now,
                        started_at,
                    ),
                )
                if reviewed_stage is not None:
                    if conn.execute(
                        "SELECT 1 FROM decisions WHERE kind='input' AND occurrence_id=?",
                        (occurrence_id,),
                    ).fetchone():
                        raise StageOccurrenceConflict("This launch form has already started a run")
                    receipt = conn.execute(
                        """
                        INSERT INTO stage_gates (run_id, stage_id, kind, occurrence_id, fields_json, status, created_at, decided_at)
                        VALUES (?, ?, 'input', ?, ?, 'APPROVED', ?, ?)
                        ON CONFLICT(occurrence_id) DO NOTHING
                    """,
                        (
                            resolved_run_id,
                            reviewed_stage.stage_id,
                            occurrence_id,
                            json.dumps([field.model_dump() for field in reviewed_stage.inputs]),
                            now,
                            now,
                        ),
                    )
                    if not receipt.rowcount:
                        raise StageOccurrenceConflict("This launch form has already started a run")
                    gate_row = conn.execute(
                        "SELECT * FROM stage_gates WHERE occurrence_id=?", (occurrence_id,)
                    ).fetchone()
                    request = decisions.gate_request(
                        _row_to_gate(gate_row), stage_label or reviewed_stage.stage_id
                    )
                    keys = [f.ref[1:] for f in reviewed_stage.inputs]
                    request.answer = {key: inputs_dict[key] for key in keys if key in inputs_dict}
                    request.input_sources = {
                        key: value for key, value in (input_sources or {}).items() if key in keys
                    }
                    request.source = "api"
                    decisions.record(conn, resolved_run_id, request)
                    conn.execute(
                        "UPDATE runs SET launch_hash=? WHERE id=?", (launch_hash, resolved_run_id)
                    )
                for nid in node_ids:
                    conn.execute(
                        """
                        INSERT INTO node_runs (run_id, node_id, status, cache_hit, attempt)
                        VALUES (?, ?, ?, 0, 0)
                        """,
                        (resolved_run_id, nid, NodeStatus.PENDING.value),
                    )
                rdir = self.run_dir(resolved_run_id)
                (rdir / "logs").mkdir(parents=True, exist_ok=True)
                for nid in node_ids:
                    ndir = self.node_dir(resolved_run_id, nid)
                    (ndir / "inputs").mkdir(parents=True, exist_ok=True)
                    (ndir / "workdir").mkdir(parents=True, exist_ok=True)

                atomic_write_bytes(rdir / "workflow.snapshot.yaml", workflow_bytes)
                atomic_write_bytes(rdir / ".workflow.baseline.yaml", workflow_bytes)
                atomic_write_bytes(rdir / ".workflow.accepted.yaml", workflow_bytes)
                if layout_bytes is not None:
                    atomic_write_bytes(rdir / "layout.snapshot.json", layout_bytes)

                manifest = {
                    "schema": 1,
                    "run_id": resolved_run_id,
                    "title": title,
                    "workflow_path": workflow_path,
                    "workflow_sha256": workflow_sha256,
                    "plynx_version": PLYNX_VERSION,
                    "created_at": now,
                    "run_inputs": inputs_dict,
                    "input_review_mode": input_review_mode,
                    "input_sources": dict(input_sources or {}),
                }
                atomic_write_text(
                    rdir / "run_manifest.json",
                    json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                )
                events_path = rdir / "events.jsonl"
                if not events_path.exists():
                    events_path.touch()

                conn.execute("COMMIT;")
            except BaseException:
                conn.execute("ROLLBACK;")
                raise

        return resolved_run_id

    def duplicate_run(self, run_id: str) -> str:
        """Publish an independent copy of an idle run."""
        from plynx.cas.blob_store import BlobStore

        token = self.claim_run(run_id, "duplicate")
        try:
            self.reconcile_patch_application(run_id)
            state = self.get_run_state(run_id, owner_token=token)
            assert state is not None
            accepted = self._accepted_snapshot_bytes(run_id, state.workflow_sha256)
            now = time.time()
            child_id = generate_run_id(now)
            staging = self.plynx_dir / f"duplicate-{child_id}"
            destination = self.run_dir(child_id)
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if (
                    staging.exists()
                    or destination.exists()
                    or conn.execute(
                        "SELECT 1 FROM runs WHERE id=? OR duplicating_child_id=?",
                        (child_id, child_id),
                    ).fetchone()
                ):
                    raise StoreError(f"Run ID {child_id!r} already exists")
                if not conn.execute(
                    "UPDATE runs SET duplicating_child_id=? WHERE id=? AND owner_token=?",
                    (child_id, run_id, token),
                ).rowcount:
                    raise RunOwnershipError(f"Run {run_id!r} has no matching duplication claim")
                conn.commit()

            duplication.stage_files(
                self.run_dir(run_id),
                staging,
                child_id,
                state,
                accepted,
                now,
                BlobStore.from_workspace(self.workspace_root),
            )
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if not conn.execute(
                    "UPDATE runs SET duplicating_child_id=NULL WHERE id=? AND owner_token=? "
                    "AND duplicating_child_id=?",
                    (run_id, token, child_id),
                ).rowcount:
                    raise RunOwnershipError(f"Run {run_id!r} has no matching duplication claim")
                duplication.copy_records(conn, run_id, child_id, now)
                staging.rename(destination)
                conn.commit()
            return child_id
        finally:
            self.release_ownership(run_id, token)

    def _discard_duplicate(self, conn: sqlite3.Connection, run_id: str, child_id: str) -> None:
        """Undo an interrupted publication under the source's claim and SQLite write lock."""
        from plynx.cas.materialize import safe_rmtree

        if not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{6}", child_id):
            raise StoreError(f"Invalid reserved child ID {child_id!r}")
        safe_rmtree(self.plynx_dir / f"duplicate-{child_id}")
        # The directory may already have been renamed when the transaction rolled back.
        if not conn.execute("SELECT 1 FROM runs WHERE id=?", (child_id,)).fetchone():
            safe_rmtree(self.run_dir(child_id))
        conn.execute("UPDATE runs SET duplicating_child_id=NULL WHERE id=?", (run_id,))

    def launch_receipt(self, occurrence_id: str, launch_hash: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT r.id, r.launch_hash FROM runs r JOIN decisions d
                            ON d.run_id=r.id WHERE d.kind='input' AND d.occurrence_id=?""",
                (occurrence_id,),
            ).fetchone()
        if row is None:
            return None
        if row["launch_hash"] != launch_hash:
            raise StageOccurrenceConflict("This occurrence belongs to a different request")
        return str(row["id"])

    def add_node_runs(self, run_id: str, node_ids: Sequence[str]) -> None:
        """Create node directories and insert ``PENDING`` rows for dynamically added nodes."""
        if not node_ids:
            return
        for nid in node_ids:
            ndir = self.node_dir(run_id, nid)
            (ndir / "inputs").mkdir(parents=True, exist_ok=True)
            (ndir / "workdir").mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for nid in node_ids:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO node_runs (run_id, node_id, status, cache_hit, attempt)
                        VALUES (?, ?, ?, 0, 0)
                        """,
                        (run_id, nid, NodeStatus.PENDING.value),
                    )
                conn.execute("COMMIT;")
            except BaseException:
                conn.execute("ROLLBACK;")
                raise

    def update_workflow_snapshot(
        self, run_id: str, workflow_bytes: bytes, *, superseded_nodes: Sequence[str] = ()
    ) -> str:
        """Atomically persist an accepted ``workflow.snapshot.yaml`` mutation and update SHA-256."""
        rdir = self.run_dir(run_id)
        workflow_sha256 = hashlib.sha256(workflow_bytes).hexdigest()
        atomic_write_bytes(rdir / "workflow.snapshot.yaml", workflow_bytes)
        atomic_write_bytes(rdir / ".workflow.accepted.yaml", workflow_bytes)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany(
                """UPDATE decisions SET outcome='superseded', decided_at=?
                WHERE run_id=? AND kind='checkpoint' AND outcome='open' AND occurrence_id IN
                (SELECT occurrence_id FROM checkpoints WHERE run_id=? AND node_id=?)""",
                [(time.time(), run_id, run_id, nid) for nid in superseded_nodes],
            )
            conn.execute(
                "UPDATE runs SET workflow_sha256 = ? WHERE id = ?",
                (workflow_sha256, run_id),
            )
            conn.commit()
        manifest_path = rdir / "run_manifest.json"
        if manifest_path.is_file():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest_data["workflow_sha256"] = workflow_sha256
                atomic_write_text(
                    manifest_path,
                    json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n",
                )
            except Exception:
                pass
        return workflow_sha256

    def reconcile_patch_application(self, run_id: str) -> None:
        """Finish a validated, accepted patch before any worker can resume."""
        rdir = self.run_dir(run_id)
        journal = rdir / ".patch-application.json"
        if not journal.is_file():
            return
        patch = PatchApplication.model_validate_json(journal.read_bytes())
        candidate = patch.snapshot.encode()
        current = (rdir / "workflow.snapshot.yaml").read_bytes()
        if current != candidate and hashlib.sha256(current).hexdigest() != patch.before_sha256:
            raise StoreError("Run snapshot changed during patch application")
        self.update_workflow_snapshot(run_id, candidate, superseded_nodes=patch.superseded)
        self.add_node_runs(run_id, patch.added)
        node_dir = self.node_dir(run_id, patch.node_id)
        proposal = node_dir / "graph_patch.json"
        if proposal.exists():
            os.replace(proposal, node_dir / "graph_patch.applied.json")
        atomic_write_text(
            node_dir / "repair_replay.json",
            patch.model_dump_json(include={"next_turn", "next_checkpoint", "handled"}),
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute(
                "SELECT 1 FROM decisions WHERE run_id=? AND kind='dag_changed' AND occurrence_id=?",
                (run_id, patch.occurrence_id),
            ).fetchone()
            conn.execute(
                """UPDATE node_runs SET status='SUCCESS', bypass_cache=0, attempt=?, cache_key=?, exit_code=0,
                error=NULL, warnings_json=?, started_at=?, finished_at=? WHERE run_id=? AND node_id=?""",
                (
                    patch.attempt,
                    patch.cache_key,
                    json.dumps(patch.warnings),
                    patch.started_at,
                    patch.finished_at,
                    run_id,
                    patch.node_id,
                ),
            )
            conn.executemany(
                """UPDATE node_runs SET status='PENDING', error=NULL, exit_code=NULL,
                warnings_json=NULL, finished_at=NULL WHERE run_id=? AND node_id=?""",
                [(run_id, node) for node in patch.reset_nodes],
            )
            if not exists:
                now = time.time()
                decisions.record(
                    conn,
                    run_id,
                    DecisionOccurrence(
                        sequence=0,
                        kind="dag_changed",
                        occurrence_id=patch.occurrence_id,
                        stage_id=patch.stage_id,
                        node_id=patch.node_id,
                        label=patch.reason,
                        source=patch.source,
                        outcome="applied",
                        created_at=now,
                        decided_at=now,
                    ),
                )
            conn.commit()
        journal.unlink()

    def recover_reset(self, run_id: str) -> None:
        """Finish an interrupted reset under exclusive ownership before inspecting the run."""
        if not (self.run_dir(run_id) / node_reset.JOURNAL).is_file():
            return
        token = secrets.token_hex(16)
        if self._try_claim(run_id, "reset", token, recovery_only=True):
            try:
                self._reconcile_reset(run_id, token)
            finally:
                self.release_ownership(run_id, token)

    def reset_receipt(self, run_id: str, reset_id: str) -> DecisionOccurrence | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decisions WHERE run_id=? AND kind='node_reset' AND occurrence_id=?",
                (run_id, reset_id),
            ).fetchone()
            return decisions.from_row(row) if row else None

    def apply_node_reset(
        self, run_id: str, token: str, application: node_reset.ResetApplication
    ) -> None:
        rdir = self.run_dir(run_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_reset_owner(conn, run_id, token)
            application.inventory(conn, run_id, rdir)
            atomic_write_text(rdir / node_reset.JOURNAL, application.model_dump_json())
        self._reconcile_reset(run_id, token)

    @staticmethod
    def _require_reset_owner(conn: sqlite3.Connection, run_id: str, token: str) -> None:
        if not conn.execute(
            "SELECT 1 FROM runs WHERE id=? AND owner_token=? AND owner_kind IN ('reset','resume','auto_resume')",
            (run_id, token),
        ).fetchone():
            raise RunOwnershipError(f"Run {run_id!r} has no matching reset claim")

    def _reconcile_reset(self, run_id: str, token: str) -> None:
        rdir = self.run_dir(run_id)
        journal = rdir / node_reset.JOURNAL
        if not journal.is_file():
            return
        application = node_reset.ResetApplication.model_validate_json(journal.read_bytes())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_reset_owner(conn, run_id, token)
            if not conn.execute(
                "SELECT 1 FROM decisions WHERE run_id=? AND kind='node_reset' AND occurrence_id=?",
                (run_id, application.reset_id),
            ).fetchone():
                application.archive(rdir)
                application.archive_items(conn, run_id, rdir, self.items_dir)
                application.commit_state(conn, run_id)
            row = conn.execute(
                "SELECT run_inputs_json, input_sources_json FROM runs WHERE id=?", (run_id,)
            ).fetchone()
            conn.commit()
        self._write_manifest_inputs(run_id, json.loads(row[0]), json.loads(row[1]))
        self.event_log(run_id).append(
            "run_status", RunStatusData(run_id=run_id, status=RunStatus.PENDING)
        )
        journal.unlink()

    def reset_execution_state(self, run_id: str) -> tuple[set[str], dict[str, set[str]]]:
        with self._connect() as conn:
            bypass = {
                row[0]
                for row in conn.execute(
                    "SELECT node_id FROM node_runs WHERE run_id=? AND bypass_cache>0", (run_id,)
                )
            }
            fields: dict[str, set[str]] = {}
            for sid, ref in conn.execute(
                "SELECT stage_id, ref FROM reset_input_fields WHERE run_id=?", (run_id,)
            ):
                fields.setdefault(sid, set()).add(ref)
            return bypass, fields

    def nodes_to_start_over(self, run_id: str) -> set[str]:
        """Return selected reset roots without an attempt since that reset.

        ``bypass_cache`` is 2 when a later upstream reset set the attempt back to zero.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT node_id FROM node_runs WHERE run_id=? AND bypass_cache=1 AND attempt=0",
                (run_id,),
            )
            return {row[0] for row in rows}

    def update_run_title_owned(
        self, run_id: str, title: str | None, *, notify_unchanged: bool = False
    ) -> None:
        """Write a title and publish the change while the caller owns the run."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT title, status, error FROM runs WHERE id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(f"Run {run_id!r} not found")
            changed = row["title"] != title
            if not changed and not notify_unchanged:
                return

            manifest_path = self.run_dir(run_id) / "run_manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["title"] = title
            conn.execute("UPDATE runs SET title=? WHERE id=?", (title, run_id))
            atomic_write_text(
                manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
            )
            conn.commit()

        self.event_log(run_id).append(
            "run_status",
            RunStatusData(run_id=run_id, status=row["status"], error=row["error"], title=title),
        )

    def set_run_title(self, run_id: str, title: str | None) -> None:
        """Claim an idle run, update its title, and release the claim."""
        token = self.claim_run(run_id, "rename")
        try:
            self.update_run_title_owned(run_id, title, notify_unchanged=True)
        finally:
            self.release_ownership(run_id, token)

    def update_run_status(
        self,
        run_id: str,
        status: RunStatus,
        *,
        started_at: float | None = None,
        finished_at: float | None = None,
        error: str | None = None,
    ) -> None:
        """Update the status and optional timestamps/error on a ``runs`` row."""
        sets = ["status = ?"]
        params: list[Any] = [status.value]
        if started_at is not None:
            sets.append("started_at = ?")
            params.append(started_at)
        if finished_at is not None:
            sets.append("finished_at = ?")
            params.append(finished_at)
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        params.append(run_id)
        sql = f"UPDATE runs SET {', '.join(sets)} WHERE id = ?"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(sql, params)
            if status == RunStatus.CANCELED:
                self._cancel_decisions(
                    conn, run_id, finished_at if finished_at is not None else time.time()
                )
            conn.commit()

    def update_node_status(
        self,
        run_id: str,
        node_id: str,
        status: NodeStatus,
        *,
        cache_hit: bool | None = None,
        cache_key: str | None = None,
        attempt: int | None = None,
        exit_code: int | None = None,
        error: str | None = None,
        warnings: Sequence[str] | None = None,
        started_at: float | None = None,
        finished_at: float | None = None,
    ) -> None:
        """Update a ``node_runs`` row."""
        sets = ["status = ?"]
        if status == NodeStatus.SUCCESS:
            sets.append("bypass_cache = 0")
        params: list[Any] = [status.value]
        if cache_hit is not None:
            sets.append("cache_hit = ?")
            params.append(1 if cache_hit else 0)
        if cache_key is not None:
            sets.append("cache_key = ?")
            params.append(cache_key)
        if attempt is not None:
            sets.append("attempt = ?")
            params.append(attempt)
        if exit_code is not None:
            sets.append("exit_code = ?")
            params.append(exit_code)
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        if warnings is not None:
            sets.append("warnings_json = ?")
            params.append(json.dumps(list(warnings), ensure_ascii=False))
        if started_at is not None:
            sets.append("started_at = ?")
            params.append(started_at)
        if finished_at is not None:
            sets.append("finished_at = ?")
            params.append(finished_at)
        params.extend([run_id, node_id])
        sql = f"UPDATE node_runs SET {', '.join(sets)} WHERE run_id = ? AND node_id = ?"
        with self._connect() as conn:
            conn.execute(sql, params)

    def reset_node_for_retry(self, run_id: str, node_id: str) -> None:
        """Reset a non-succeeded node to ``PENDING`` while preserving its ``attempt`` counter."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE node_runs
                SET status = 'PENDING', exit_code = NULL, error = NULL,
                    warnings_json = NULL, finished_at = NULL
                WHERE run_id = ? AND node_id = ?
                """,
                (run_id, node_id),
            )

    def release_ownership(self, run_id: str, token: str) -> None:
        """Release only the operation identified by token."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            interrupted = conn.execute(
                "SELECT duplicating_child_id FROM runs WHERE id=? AND owner_token=?",
                (run_id, token),
            ).fetchone()
            if interrupted and interrupted[0]:
                self._discard_duplicate(conn, run_id, interrupted[0])
            # A task may be canceled after run creation or activation and before dispatch.
            now = time.time()
            abandoned = conn.execute(
                "UPDATE runs SET status='FAILED', error='engine_died', finished_at=? "
                "WHERE id=? AND owner_token=? AND status='RUNNING'",
                (now, run_id, token),
            )
            if abandoned.rowcount:
                conn.execute(
                    "UPDATE node_runs SET status='FAILED', error='engine_died', finished_at=? "
                    "WHERE run_id=? AND status IN ('RUNNING', 'BUILDING_ENVIRONMENT')",
                    (now, run_id),
                )
                self.event_log(run_id).append(
                    "run_status",
                    RunStatusData(run_id=run_id, status=RunStatus.FAILED, error="engine_died"),
                )
            conn.execute(
                "UPDATE runs SET owner_pid=NULL, owner_token=NULL, owner_kind=? "
                "WHERE id=? AND owner_token=?",
                (
                    "reset" if (self.run_dir(run_id) / node_reset.JOURNAL).exists() else None,
                    run_id,
                    token,
                ),
            )
            conn.commit()

    def claim_run(
        self,
        run_id: str,
        operation: Literal["resume", "auto_resume", "reset", "duplicate", "rename"],
        *,
        handoff_timeout: float = 10.0,
    ) -> str:
        """Claim an eligible run. Idle operations can reserve a waiting scheduler's release."""
        token = secrets.token_hex(16)
        deadline = time.monotonic() + handoff_timeout
        try:
            while True:
                if operation != "reset":
                    self.recover_reset(run_id)
                if self._try_claim(run_id, operation, token):
                    break
                if time.monotonic() >= deadline:
                    raise RunOwnershipError(
                        f"Timed out waiting for run {run_id!r} to yield ownership"
                    )
                time.sleep(0.05)
            if operation == "reset":
                try:
                    self._reconcile_reset(run_id, token)
                except BaseException:
                    self.release_ownership(run_id, token)
                    raise
        except BaseException:
            if operation in _IDLE_OPERATIONS:
                with self._connect() as conn:
                    conn.execute(
                        "UPDATE runs SET handoff_token=NULL, handoff_pid=NULL "
                        "WHERE id=? AND handoff_token=?",
                        (run_id, token),
                    )
            raise
        return token

    def _try_claim(
        self, run_id: str, operation: str, token: str, *, recovery_only: bool = False
    ) -> bool:
        from plynx.engine.procgroup import is_pid_alive

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if recovery_only and not (self.run_dir(run_id) / node_reset.JOURNAL).exists():
                return False
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise RunNotFoundError(f"No run matching {run_id!r}")
            if row["handoff_token"] not in (None, token) and is_pid_alive(row["handoff_pid"]):
                raise RunOwnershipError(f"Run {run_id!r} has an ownership handoff in progress")

            status = RunStatus(row["status"])
            pid = row["owner_pid"]
            # Before schema 5, terminal rows retained their last scheduler PID.
            live_owner = (
                (row["owner_token"] or status in (RunStatus.WAITING_FOR_USER, RunStatus.RUNNING))
                and pid is not None
                and is_pid_alive(pid)
            )
            if (
                live_owner
                and status in (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELED)
                and row["owner_kind"] in ("scheduler", "resume", "auto_resume")
            ):
                return False
            if live_owner and not (
                operation in _IDLE_OPERATIONS
                and not recovery_only
                and row["owner_kind"] == "scheduler"
                and status == RunStatus.WAITING_FOR_USER
                and not row["cancel_requested"]
            ):
                raise RunOwnershipError(
                    f"Run {run_id!r} is currently owned by live process PID {pid}"
                )

            if operation != "reset" and (self.run_dir(run_id) / node_reset.JOURNAL).exists():
                return False
            if (
                operation == "duplicate"
                and status in (RunStatus.PENDING, RunStatus.WAITING_FOR_USER)
                and row["cancel_requested"]
            ):
                raise RunOwnershipError(f"Run {run_id!r} has a pending cancellation")
            if operation not in _IDLE_OPERATIONS and status == RunStatus.SUCCESS:
                raise RunOwnershipError(f"Run {run_id!r} already succeeded and cannot be resumed")
            if status == RunStatus.RUNNING or (
                operation == "auto_resume" and status != RunStatus.WAITING_FOR_USER
            ):
                raise RunOwnershipError(f"Run {run_id!r} is {status}")
            active = conn.execute(
                "SELECT node_id FROM node_runs WHERE run_id=? "
                "AND status IN ('RUNNING','BUILDING_ENVIRONMENT') LIMIT 1",
                (run_id,),
            ).fetchone()
            if active:
                raise RunOwnershipError(f"Run {run_id!r} has active node {active['node_id']!r}")
            if not live_owner and row["duplicating_child_id"]:
                self._discard_duplicate(conn, run_id, row["duplicating_child_id"])
            if live_owner:
                conn.execute(
                    "UPDATE runs SET handoff_token=?, handoff_pid=? WHERE id=?",
                    (token, os.getpid(), run_id),
                )
            else:
                conn.execute(
                    "UPDATE runs SET owner_token=?, owner_pid=?, owner_kind=?, "
                    "handoff_token=NULL, handoff_pid=NULL WHERE id=?",
                    (token, os.getpid(), operation, run_id),
                )
            conn.commit()
            return not live_owner

    def continue_waiting_scheduler(self, run_id: str) -> bool:
        """Serialize the next dispatch with a reset reservation."""
        with self._connect() as conn:
            return bool(
                conn.execute(
                    "UPDATE runs SET status='RUNNING' WHERE id=? AND owner_kind='scheduler' "
                    "AND status='WAITING_FOR_USER' AND handoff_token IS NULL",
                    (run_id,),
                ).rowcount
            )

    def handoff_requested(self, run_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT handoff_token FROM runs WHERE id=?", (run_id,)).fetchone()
            return row is not None and row[0] is not None

    def begin_resume(self, run_id: str, token: str) -> RunState:
        """Reopen canceled requests and start execution under the prepared resume claim."""
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT status, cancel_requested FROM runs WHERE id=? AND owner_token=? "
                    "AND owner_kind IN ('resume','auto_resume')",
                    (run_id, token),
                ).fetchone()
                if row is None:
                    raise RunOwnershipError(f"Run {run_id!r} has no matching resume claim")
                current_status = RunStatus(row["status"])
                if (
                    current_status in (RunStatus.CANCELED, RunStatus.PENDING)
                    or row["cancel_requested"]
                ):
                    canceled = conn.execute(
                        """SELECT * FROM decisions WHERE run_id=?
                        AND outcome='canceled' ORDER BY sequence""",
                        (run_id,),
                    ).fetchall()
                    for old in canceled:
                        request = decisions.from_row(old)
                        new_id = secrets.token_hex(16)
                        table = "checkpoints" if request.kind == "checkpoint" else "stage_gates"
                        changed = conn.execute(
                            f"UPDATE {table} SET occurrence_id=?, created_at=? WHERE run_id=? AND occurrence_id=?",
                            (new_id, now, run_id, request.occurrence_id),
                        )
                        if changed.rowcount:
                            request.occurrence_id = new_id
                            request.created_at = now
                            request.decided_at = None
                            request.outcome = "open"
                            decisions.record(conn, run_id, request)
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'RUNNING',
                        owner_kind = 'scheduler',
                        cancel_requested = 0,
                        finished_at = NULL,
                        error = NULL,
                        started_at = COALESCE(started_at, ?)
                    WHERE id = ?
                    """,
                    (now, run_id),
                )
                conn.execute("COMMIT;")
            except BaseException:
                conn.execute("ROLLBACK;")
                raise

        state = self.get_run_state(run_id)
        assert state is not None
        return state

    def reconcile_dead_owners(
        self,
        *,
        is_alive: Callable[[int], bool] | None = None,
    ) -> list[str]:
        """Mark active runs whose ``owner_pid`` is gone as ``FAILED`` (``engine_died``)."""
        if is_alive is None:
            from plynx.engine.procgroup import is_pid_alive

            check_alive: Callable[[int], bool] = is_pid_alive
        else:
            check_alive = is_alive

        with self._connect() as conn:
            candidates = conn.execute(
                """
                SELECT id, owner_pid, owner_token, owner_kind, handoff_token, handoff_pid
                FROM runs
                WHERE owner_kind='reset' OR owner_token IS NOT NULL OR handoff_token IS NOT NULL OR
                    (status IN ('RUNNING', 'WAITING_FOR_USER') AND owner_pid IS NOT NULL)
                """
            ).fetchall()

        reaped: list[str] = []
        now = time.time()
        for cand in candidates:
            run_id = str(cand["id"])
            if cand["handoff_token"] is not None and not check_alive(cand["handoff_pid"]):
                with self._connect() as conn:
                    conn.execute(
                        "UPDATE runs SET handoff_token=NULL, handoff_pid=NULL "
                        "WHERE id=? AND handoff_token=?",
                        (run_id, cand["handoff_token"]),
                    )
            owner_pid = cand["owner_pid"]
            if cand["owner_kind"] == "reset" and (owner_pid is None or not check_alive(owner_pid)):
                if owner_pid is not None:
                    self.release_ownership(run_id, cand["owner_token"])
                # Another process may already be finishing the same journal.
                with suppress(RunOwnershipError):
                    self.recover_reset(run_id)
                continue
            if owner_pid is None or check_alive(owner_pid):
                continue

            if cand["owner_kind"] not in (None, "scheduler"):
                self.release_ownership(run_id, cand["owner_token"])
                continue

            orphaned_nodes: list[tuple[str, int]] = []
            transitioned = False
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cursor = conn.execute(
                        """
                        UPDATE runs
                        SET status = 'FAILED',
                            error = 'engine_died',
                            finished_at = ?,
                            owner_pid = NULL, owner_token = NULL, owner_kind = NULL
                        WHERE id = ? AND owner_pid = ? AND owner_token IS ? AND status IN ('RUNNING', 'WAITING_FOR_USER')
                        """,
                        (now, run_id, owner_pid, cand["owner_token"]),
                    )
                    if cursor.rowcount == 1:
                        transitioned = True
                        node_rows = conn.execute(
                            """
                            SELECT node_id, attempt
                            FROM node_runs
                            WHERE run_id = ? AND status IN ('RUNNING', 'BUILDING_ENVIRONMENT')
                            """,
                            (run_id,),
                        ).fetchall()
                        for nrow in node_rows:
                            orphaned_nodes.append((str(nrow["node_id"]), int(nrow["attempt"])))
                        if orphaned_nodes:
                            conn.execute(
                                """
                                UPDATE node_runs
                                SET status = 'FAILED',
                                    error = 'engine_died',
                                    finished_at = ?
                                WHERE run_id = ? AND status IN ('RUNNING', 'BUILDING_ENVIRONMENT')
                                """,
                                (now, run_id),
                            )
                    conn.execute("COMMIT;")
                except BaseException:
                    conn.execute("ROLLBACK;")
                    raise

            if transitioned:
                reaped.append(run_id)
                if self.run_dir(run_id).is_dir():
                    event_log = self.event_log(run_id)
                    for nid, attempt in orphaned_nodes:
                        event_log.append(
                            "node_status",
                            NodeStatusData(
                                run_id=run_id,
                                node_id=nid,
                                status=NodeStatus.FAILED,
                                cache_hit=False,
                                attempt=attempt,
                                error="engine_died",
                            ),
                        )
                    event_log.append(
                        "run_status",
                        RunStatusData(
                            run_id=run_id,
                            status=RunStatus.FAILED,
                            error="engine_died",
                        ),
                    )

        return reaped

    def request_cancel(self, run_id: str) -> None:
        """Set ``cancel_requested = 1`` on a run."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            changed = conn.execute(
                "UPDATE runs SET cancel_requested=1 WHERE id=? AND owner_kind IS NOT 'reset' AND owner_kind IS NOT 'duplicate' AND owner_kind IS NOT 'rename' "
                "AND handoff_token IS NULL AND status IN ('PENDING','RUNNING','WAITING_FOR_USER')",
                (run_id,),
            )
            if not changed.rowcount:
                raise RunOwnershipError(f"Run {run_id!r} is unavailable for cancellation")
            self._cancel_decisions(conn, run_id, time.time())
            conn.commit()

    @staticmethod
    def _cancel_decisions(conn: sqlite3.Connection, run_id: str, now: float) -> None:
        conn.execute(
            """UPDATE decisions SET outcome='canceled', decided_at=?
                        WHERE run_id=? AND outcome='open'""",
            (now, run_id),
        )

    @staticmethod
    def _record_open(conn: sqlite3.Connection, run_id: str, request: DecisionOccurrence) -> None:
        row = conn.execute(
            "SELECT status, cancel_requested FROM runs WHERE id=?", (run_id,)
        ).fetchone()
        if row["cancel_requested"] or row["status"] == "CANCELED":
            request.outcome = "canceled"
            request.decided_at = request.created_at
        decisions.record(conn, run_id, request)

    def is_cancel_requested(self, run_id: str) -> bool:
        """Return whether cancellation has been requested for ``run_id``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            return bool(row["cancel_requested"]) if row is not None else False

    def create_checkpoint(
        self,
        run_id: str,
        node_id: str,
        checkpoint_id: str,
        question: str,
        *,
        options: Sequence[str] | None = None,
        allow_freeform: bool = False,
        typed: dict[str, Any] | None = None,
        questions: Sequence[CheckpointQuestionState] | None = None,
        stage_id: str | None = None,
        created_at: float | None = None,
    ) -> CheckpointState:
        """Freeze a prompt on first arrival. Replay preserves the original request and answer."""
        now = time.time() if created_at is None else created_at
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            occurrence_id = f"{node_id}.{checkpoint_id}"
            if (
                typed is not None
                or conn.execute(
                    "SELECT 1 FROM runs WHERE id=? AND parent_run_id IS NOT NULL UNION ALL "
                    "SELECT 1 FROM decisions WHERE run_id=? AND kind='checkpoint' AND occurrence_id=?",
                    (run_id, run_id, occurrence_id),
                ).fetchone()
            ):
                occurrence_id = secrets.token_hex(16)
            inserted = conn.execute(
                """
                INSERT INTO checkpoints (run_id,node_id,checkpoint_id,occurrence_id,question,options_json,
                    allow_freeform,questions_json,typed_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id,node_id,checkpoint_id) DO NOTHING""",
                (
                    run_id,
                    node_id,
                    checkpoint_id,
                    occurrence_id,
                    question,
                    json.dumps(options) if options is not None else None,
                    allow_freeform,
                    json.dumps([q.model_dump() for q in questions or []]),
                    json.dumps(typed) if typed is not None else None,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id=? AND node_id=? AND checkpoint_id=?",
                (run_id, node_id, checkpoint_id),
            ).fetchone()
            cp = _row_to_checkpoint(row)
            if inserted.rowcount:
                self._record_open(conn, run_id, decisions.checkpoint_request(cp, stage_id))
            conn.commit()
            return cp

    def answer_checkpoint(
        self,
        run_id: str,
        node_id: str,
        checkpoint_id: str,
        answer: str,
        *,
        answered_at: float | None = None,
        occurrence_id: str | None = None,
        source: str | None = None,
        allow_retry: bool = True,
    ) -> bool:
        """Accept the first valid answer or an identical retry of that occurrence."""
        now = time.time() if answered_at is None else answered_at
        if occurrence_id is None:
            occurrence_id = f"{node_id}.{checkpoint_id}"
        frozen = self.get_checkpoint(run_id, node_id, checkpoint_id)
        if frozen is None or frozen.occurrence_id != occurrence_id:
            return False
        validated_registry = None
        if frozen.typed is not None and frozen.answer is None:
            from plynx.engine.typed_reviews import ReviewChanged, revision, validate_review

            validated_registry = validate_review(self.workspace_root, frozen.typed, answer)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT c.*, r.cancel_requested, r.status FROM checkpoints c
                JOIN runs r ON r.id=c.run_id JOIN decisions d ON d.run_id=c.run_id
                    AND d.kind='checkpoint' AND d.occurrence_id=c.occurrence_id
                WHERE c.run_id=? AND c.node_id=? AND c.checkpoint_id=? AND c.occurrence_id=?
                    AND r.owner_kind IS NOT 'reset' AND r.owner_kind IS NOT 'duplicate' AND r.owner_kind IS NOT 'rename' AND r.handoff_token IS NULL
                    AND d.outcome IN ('open','answered')""",
                (run_id, node_id, checkpoint_id, occurrence_id),
            ).fetchone()
            if row is None:
                return False
            cp = _row_to_checkpoint(row)
            if (
                validated_registry is not None
                and cp.typed
                and revision(validated_registry, cp.typed["op"]) != cp.typed["revision"]
            ):
                raise ReviewChanged("Operation changed during validation")
            if cp.typed != frozen.typed:
                return False
            try:
                decoded = cp.validate_answer(answer)
            except ValueError:
                return False
            if cp.answer is not None:
                if cp.typed is not None:
                    return allow_retry and decisions.fingerprint(decoded) == decisions.fingerprint(
                        json.loads(cp.answer)
                    )
                return allow_retry and decoded == (
                    cp.answers if cp.answers is not None else cp.answer
                )
            if row["cancel_requested"] or row["status"] not in (
                "RUNNING",
                "WAITING_FOR_USER",
                "PENDING",
            ):
                return False
            conn.execute(
                """UPDATE checkpoints SET answer=?, answered_at=?
                         WHERE run_id=? AND node_id=? AND checkpoint_id=?""",
                (
                    json.dumps(decoded, ensure_ascii=False)
                    if isinstance(decoded, dict)
                    else decoded,
                    now,
                    run_id,
                    node_id,
                    checkpoint_id,
                ),
            )
            decisions.resolve(
                conn, run_id, "checkpoint", occurrence_id, now, decoded, decoded, source
            )
            conn.commit()
            return True

    def get_checkpoint(
        self,
        run_id: str,
        node_id: str,
        checkpoint_id: str,
    ) -> CheckpointState | None:
        """Fetch a single checkpoint state."""
        self.recover_reset(run_id)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM checkpoints
                WHERE run_id = ? AND node_id = ? AND checkpoint_id = ?
                """,
                (run_id, node_id, checkpoint_id),
            ).fetchone()
        if row is None:
            return None
        return _row_to_checkpoint(row, node_dir=self.node_dir(run_id, node_id))

    def get_typed_review(self, run_id: str, occurrence_id: str) -> dict[str, Any] | None:
        """Return the frozen ``typed`` request for an active or archived checkpoint occurrence."""
        self.recover_reset(run_id)
        with self._connect() as conn:
            row = conn.execute(
                """SELECT request_json FROM decisions
                   WHERE run_id = ? AND kind = 'checkpoint' AND occurrence_id = ?""",
                (run_id, occurrence_id),
            ).fetchone()
            if row is not None:
                typed = json.loads(str(row["request_json"])).get("typed")
                if isinstance(typed, dict):
                    return typed
            cp_row = conn.execute(
                "SELECT typed_json FROM checkpoints WHERE run_id = ? AND occurrence_id = ?",
                (run_id, occurrence_id),
            ).fetchone()
            if cp_row is not None and cp_row["typed_json"]:
                typed = json.loads(str(cp_row["typed_json"]))
                if isinstance(typed, dict):
                    return typed
        return None

    def create_stage_gate(
        self,
        run_id: str,
        stage_id: str,
        *,
        kind: StageGateKind = StageGateKind.APPROVAL,
        fields: Sequence[StageInputField] = (),
        label: str | None = None,
        created_at: float | None = None,
    ) -> StageGateState:
        """Create a ``WAITING`` stage gate row for ``(run_id, stage_id, kind)``."""
        now = time.time() if created_at is None else created_at
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (
                kind == StageGateKind.INPUT
                and conn.execute(
                    "SELECT 1 FROM reset_input_fields WHERE run_id=? AND stage_id=?",
                    (run_id, stage_id),
                ).fetchone()
            ):
                # A disjoint open form can finish before the queued reset form.
                conn.execute(
                    """DELETE FROM stage_gates WHERE run_id=? AND stage_id=?
                    AND kind='input' AND status='APPROVED'""",
                    (run_id, stage_id),
                )
            inserted = conn.execute(
                """
                INSERT INTO stage_gates (run_id, stage_id, kind, occurrence_id, fields_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'WAITING', ?)
                ON CONFLICT(run_id, stage_id, kind) DO NOTHING
                """,
                (
                    run_id,
                    stage_id,
                    kind.value,
                    secrets.token_hex(16),
                    json.dumps([f.model_dump() for f in fields]),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM stage_gates WHERE run_id=? AND stage_id=? AND kind=?",
                (run_id, stage_id, kind),
            ).fetchone()
            gate = _row_to_gate(row)
            if inserted.rowcount:
                self._record_open(conn, run_id, decisions.gate_request(gate, label or stage_id))
                if kind == StageGateKind.INPUT:
                    conn.execute(
                        "DELETE FROM reset_input_fields WHERE run_id=? AND stage_id=?",
                        (run_id, stage_id),
                    )
            conn.commit()
            return gate

    def update_run_inputs(
        self,
        run_id: str,
        new_inputs: Mapping[str, Any],
        *,
        sources: Mapping[str, InputSource] | None = None,
        waiting_gate: StageGateState | None = None,
    ) -> dict[str, Any]:
        """Merge ``new_inputs`` into the run's ``run_inputs_json`` and update the manifest."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM runs WHERE id=? AND (owner_kind IN ('reset','duplicate','rename') OR handoff_token IS NOT NULL)",
                (run_id,),
            ).fetchone():
                raise RunOwnershipError(f"Run {run_id!r} is unavailable for input changes")
            if (
                waiting_gate is not None
                and not conn.execute(
                    """SELECT 1 FROM stage_gates g JOIN runs r ON r.id=g.run_id
                JOIN decisions d ON d.run_id=g.run_id AND d.occurrence_id=g.occurrence_id AND d.kind=g.kind
                WHERE g.run_id=? AND g.occurrence_id=? AND g.status='WAITING' AND d.outcome='open'
                AND r.owner_kind IS NOT 'reset' AND r.owner_kind IS NOT 'duplicate' AND r.owner_kind IS NOT 'rename' AND r.handoff_token IS NULL
                AND r.cancel_requested=0 AND r.status IN ('RUNNING','WAITING_FOR_USER','PENDING')""",
                    (run_id, waiting_gate.occurrence_id),
                ).fetchone()
            ):
                raise StoreError(f"Stage {waiting_gate.stage_id!r} gate is already closed")
            values = self._merge_run_inputs(conn, run_id, new_inputs, sources or {})
            conn.commit()
            return values

    def _merge_run_inputs(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        inputs: Mapping[str, Any],
        sources: Mapping[str, InputSource],
    ) -> dict[str, Any]:
        row = conn.execute(
            "SELECT run_inputs_json, input_sources_json FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise RunNotFoundError(f"Run {run_id!r} not found")
        values: dict[str, Any] = json.loads(row["run_inputs_json"])
        origins = json.loads(row["input_sources_json"])
        values.update(inputs)
        origins.update(sources)
        conn.execute(
            "UPDATE runs SET run_inputs_json = ?, input_sources_json = ? WHERE id = ?",
            (json.dumps(values), json.dumps(origins), run_id),
        )
        self._write_manifest_inputs(run_id, values, origins)
        return values

    def _write_manifest_inputs(
        self, run_id: str, values: Mapping[str, Any], origins: Mapping[str, str]
    ) -> None:
        manifest_path = self.run_dir(run_id) / "run_manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest.update(run_inputs=values, input_sources=origins)
            atomic_write_text(
                manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
            )

    def approve_stage_gate(
        self,
        run_id: str,
        stage_id: str,
        *,
        kind: StageGateKind,
        occurrence_id: str,
        inputs: Mapping[str, Any] | None = None,
        sources: Mapping[str, InputSource] | None = None,
        submitted: Mapping[str, Any] | None = None,
        source: str | None = None,
        allow_retry: bool = True,
    ) -> bool:
        """Commit one answer and its effective values before the scheduler can dispatch."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            payload = submitted if submitted is not None else inputs or {}
            cursor = conn.execute(
                """
                UPDATE stage_gates SET status = 'APPROVED', decided_at = ?
                WHERE run_id = ? AND stage_id = ? AND kind = ? AND occurrence_id = ?
                  AND status = 'WAITING' AND EXISTS (
                    SELECT 1 FROM decisions d WHERE d.run_id=stage_gates.run_id
                      AND d.occurrence_id=stage_gates.occurrence_id AND d.kind=stage_gates.kind
                      AND d.outcome='open') AND EXISTS (
                    SELECT 1 FROM runs WHERE id = ? AND cancel_requested = 0
                      AND owner_kind IS NOT 'reset' AND owner_kind IS NOT 'duplicate' AND owner_kind IS NOT 'rename' AND handoff_token IS NULL
                      AND status IN ('RUNNING', 'WAITING_FOR_USER', 'PENDING'))
            """,
                (now, run_id, stage_id, kind.value, occurrence_id, run_id),
            )
            if cursor.rowcount != 1:
                return allow_retry and self._same_stage_submission(
                    conn, run_id, stage_id, kind, occurrence_id, payload
                )
            merged_sources = dict(sources or {})
            if inputs:
                self._merge_run_inputs(conn, run_id, inputs, merged_sources)
                origins = conn.execute(
                    "SELECT input_sources_json FROM runs WHERE id=?", (run_id,)
                ).fetchone()
                merged_sources = {k: v for k, v in json.loads(origins[0]).items() if k in inputs}
            decisions.resolve(
                conn,
                run_id,
                kind,
                occurrence_id,
                now,
                dict(inputs or {}) if kind == StageGateKind.INPUT else True,
                payload,
                source,
                merged_sources,
            )
            conn.commit()
        return True

    @staticmethod
    def _same_stage_submission(
        conn: sqlite3.Connection,
        run_id: str,
        stage_id: str,
        kind: StageGateKind,
        occurrence_id: str,
        submitted: Mapping[str, Any],
    ) -> bool:
        row = conn.execute(
            """SELECT d.submission_hash FROM decisions d JOIN stage_gates g
                ON g.run_id=d.run_id AND g.kind=d.kind AND g.occurrence_id=d.occurrence_id
                WHERE d.run_id=? AND g.stage_id=? AND d.kind=? AND d.occurrence_id=? AND d.outcome='answered'""",
            (run_id, stage_id, kind, occurrence_id),
        ).fetchone()
        if row is None:
            return False
        if kind == StageGateKind.APPROVAL:
            return not submitted
        return decisions.fingerprint(submitted) == str(row["submission_hash"])

    def same_stage_submission(
        self,
        run_id: str,
        stage_id: str,
        kind: StageGateKind,
        occurrence_id: str,
        submitted: Mapping[str, Any],
    ) -> bool:
        with self._connect() as conn:
            return self._same_stage_submission(
                conn, run_id, stage_id, kind, occurrence_id, submitted
            )

    def get_stage_gate(
        self,
        run_id: str,
        stage_id: str,
        *,
        kind: StageGateKind | None = None,
    ) -> StageGateState | None:
        """Fetch a single stage gate state (active ``WAITING`` gate first when ``kind`` is None)."""
        self.recover_reset(run_id)
        with self._connect() as conn:
            if kind is not None:
                row = conn.execute(
                    """
                    SELECT *
                    FROM stage_gates
                    WHERE run_id = ? AND stage_id = ? AND kind = ?
                    """,
                    (run_id, stage_id, kind.value),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT *
                    FROM stage_gates
                    WHERE run_id = ? AND stage_id = ?
                    ORDER BY
                      CASE status WHEN 'WAITING' THEN 0 ELSE 1 END,
                      CASE kind WHEN 'approval' THEN 0 ELSE 1 END,
                      created_at DESC
                    LIMIT 1
                    """,
                    (run_id, stage_id),
                ).fetchone()
        if row is None:
            return None
        return _row_to_gate(row)

    def list_stage_gates(self, run_id: str) -> list[StageGateState]:
        """Return all stage gate rows (both ``input`` and ``approval``) for ``run_id``."""
        self.recover_reset(run_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM stage_gates
                WHERE run_id = ?
                ORDER BY created_at, stage_id, kind
                """,
                (run_id,),
            ).fetchall()
        return [_row_to_gate(row) for row in rows]

    def get_run_status(self, run_id: str) -> RunStatus | None:
        """Return the current ``RunStatus`` for ``run_id`` without loading snapshots."""
        self.recover_reset(run_id)
        with self._connect() as conn:
            row = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return RunStatus(str(row["status"]))

    def read_node_manifest(self, run_id: str, node_id: str, name: str) -> bytes | None:
        """Read a node manifest from a consistent reset generation."""
        path = self.node_dir(run_id, node_id) / name
        while True:
            self.recover_reset(run_id)
            with self._connect() as conn:
                before = conn.execute(
                    "SELECT COALESCE(MAX(sequence), 0) FROM decisions WHERE run_id=? AND kind='node_reset'",
                    (run_id,),
                ).fetchone()[0]
            try:
                data: bytes | None = path.read_bytes()
            except FileNotFoundError:
                data = None
            if (self.run_dir(run_id) / node_reset.JOURNAL).exists():
                continue
            with self._connect() as conn:
                after = conn.execute(
                    "SELECT COALESCE(MAX(sequence), 0) FROM decisions WHERE run_id=? AND kind='node_reset'",
                    (run_id,),
                ).fetchone()[0]
            if before == after:
                return data

    def get_run_state(
        self,
        run_id: str,
        *,
        accepted_snapshot: bool = False,
        owner_token: str | None = None,
        include_recorded_ports: bool = False,
    ) -> RunState | None:
        """Read SQLite and active manifests from the same reset generation."""
        while True:
            self.recover_reset(run_id)
            event_seq = self.event_log(run_id).last_sequence()
            state = self._read_run_state(run_id, accepted_snapshot, owner_token)
            if state is None:
                return None
            state.event_seq = event_seq
            if include_recorded_ports:
                from plynx.cas.blob_store import BlobStore
                from plynx.store.recorded_ports import recorded_ports

                state.recorded_ports = recorded_ports(
                    state, self.run_dir(run_id), BlobStore.from_workspace(self.workspace_root)
                )
            # A reset can start, or even finish, while the projection reads node files.
            observed = next(
                (d.sequence for d in reversed(state.decisions) if d.kind == "node_reset"), 0
            )
            if (self.run_dir(run_id) / node_reset.JOURNAL).exists():
                continue
            with self._connect() as conn:
                latest = conn.execute(
                    "SELECT COALESCE(MAX(sequence), 0) FROM decisions WHERE run_id=? AND kind='node_reset'",
                    (run_id,),
                ).fetchone()[0]
            if observed == latest:
                return state

    def _read_run_state(
        self, run_id: str, accepted_snapshot: bool, owner_token: str | None
    ) -> RunState | None:
        with self._connect() as conn:
            conn.execute("BEGIN")
            run_row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if run_row is None:
                return None
            if accepted_snapshot and owner_token is None:
                from plynx.engine.procgroup import is_pid_alive

                # A waiting scheduler can yield to reset. Other live claims cannot.
                if (run_row["handoff_pid"] and is_pid_alive(run_row["handoff_pid"])) or (
                    run_row["owner_token"]
                    and run_row["owner_kind"] != "scheduler"
                    and run_row["owner_pid"]
                    and is_pid_alive(run_row["owner_pid"])
                ):
                    raise RunOwnershipError(f"Run {run_id!r} is busy")
            if owner_token is not None and run_row["owner_token"] != owner_token:
                raise RunOwnershipError(f"Run {run_id!r} has no matching operation claim")
            node_rows = conn.execute(
                "SELECT * FROM node_runs WHERE run_id = ? ORDER BY rowid", (run_id,)
            ).fetchall()
            cp_rows = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY created_at, checkpoint_id, node_id",
                (run_id,),
            ).fetchall()
            gate_rows = conn.execute(
                "SELECT * FROM stage_gates WHERE run_id = ? ORDER BY created_at, stage_id",
                (run_id,),
            ).fetchall()

            history = [
                decisions.from_row(row)
                for row in conn.execute(
                    "SELECT * FROM decisions WHERE run_id=? ORDER BY sequence", (run_id,)
                )
            ]
        nodes = {
            str(r["node_id"]): NodeRunState(
                node_id=str(r["node_id"]),
                status=NodeStatus(str(r["status"])),
                cache_hit=bool(r["cache_hit"]),
                cache_key=r["cache_key"],
                attempt=int(r["attempt"]),
                exit_code=r["exit_code"],
                error=r["error"],
                warnings=json.loads(str(r["warnings_json"]))
                if r["warnings_json"] is not None
                else [],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
            )
            for r in node_rows
        }
        closed = {
            (request.kind, request.occurrence_id)
            for request in history
            if request.outcome in ("canceled", "superseded")
        }
        checkpoints = [
            _row_to_checkpoint(r, node_dir=self.node_dir(run_id, str(r["node_id"])))
            for r in cp_rows
            if ("checkpoint", r["occurrence_id"]) not in closed
        ]
        stage_gates: dict[str, StageGateState] = {}
        for r in gate_rows:
            if (r["kind"], r["occurrence_id"]) in closed:
                continue
            sid = str(r["stage_id"])
            gate = _row_to_gate(r)
            existing_gate = stage_gates.get(sid)
            if (
                existing_gate is None
                or gate.status == StageGateStatus.WAITING
                or (
                    existing_gate.status != StageGateStatus.WAITING
                    and gate.kind == StageGateKind.APPROVAL
                )
            ):
                stage_gates[sid] = gate
        run_inputs = json.loads(str(run_row["run_inputs_json"] or "{}"))
        run_id_str = str(run_row["id"])
        workflow_sha256 = str(run_row["workflow_sha256"])
        workflow_snapshot = None
        snapshot_path = self.run_dir(run_id_str) / "workflow.snapshot.yaml"
        if accepted_snapshot:
            workflow_snapshot = self._load_accepted_snapshot(run_id_str, workflow_sha256)
        elif snapshot_path.is_file():
            try:
                workflow_snapshot = load_workflow(snapshot_path)
            except Exception:
                workflow_snapshot = None
        layout_snapshot = None
        layout_path = self.run_dir(run_id_str) / "layout.snapshot.json"
        if layout_path.is_file():
            try:
                from plynx.api_models import WorkflowLayout

                layout_snapshot = WorkflowLayout.model_validate_json(
                    layout_path.read_text(encoding="utf-8")
                )
            except Exception:
                layout_snapshot = None
        return RunState(
            id=run_id_str,
            title=run_row["title"],
            parent_run_id=run_row["parent_run_id"],
            workflow_path=str(run_row["workflow_path"]),
            workflow_sha256=workflow_sha256,
            status=RunStatus(str(run_row["status"])),
            input_review_mode=run_row["input_review_mode"],
            input_sources=json.loads(run_row["input_sources_json"]),
            run_inputs=run_inputs if isinstance(run_inputs, dict) else {},
            owner_pid=run_row["owner_pid"],
            cancel_requested=bool(run_row["cancel_requested"]),
            pinned=bool(run_row["pinned"]),
            created_at=float(run_row["created_at"]),
            started_at=run_row["started_at"],
            finished_at=run_row["finished_at"],
            error=run_row["error"],
            nodes=nodes,
            checkpoints=checkpoints,
            decisions=history,
            stage_gates=stage_gates,
            workflow_snapshot=workflow_snapshot,
            layout_snapshot=layout_snapshot,
        )

    def _accepted_snapshot_bytes(self, run_id: str, workflow_sha256: str) -> bytes:
        rdir = self.run_dir(run_id)
        try:
            try:
                snapshot = (rdir / ".workflow.accepted.yaml").read_bytes()
            except FileNotFoundError:
                snapshot = (rdir / "workflow.snapshot.yaml").read_bytes()
            if (rdir / ".patch-application.json").exists():
                raise StoreError(f"Run {run_id!r} has an unfinished patch application")
            if hashlib.sha256(snapshot).hexdigest() != workflow_sha256:
                raise StoreError(f"Run {run_id!r} snapshot does not match the committed digest")
            return snapshot
        except (OSError, ValueError) as exc:
            raise StoreError(f"Cannot read accepted snapshot for run {run_id!r}: {exc}") from exc

    def _load_accepted_snapshot(self, run_id: str, workflow_sha256: str) -> Workflow:
        try:
            return parse_workflow_yaml(self._accepted_snapshot_bytes(run_id, workflow_sha256))
        except ValueError as exc:
            raise StoreError(f"Cannot read accepted snapshot for run {run_id!r}: {exc}") from exc

    def list_runs(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        workflow_path: str | None = None,
    ) -> list[RunSummary]:
        """Return runs ordered newest first, optionally filtered by ``workflow_path``."""
        with self._connect() as conn:
            clauses: list[str] = []
            params: list[Any] = []

            if workflow_path:
                clauses.append("workflow_path = ?")
                params.append(workflow_path)

            if cursor:
                cursor_row = conn.execute(
                    "SELECT created_at, id FROM runs WHERE id = ?",
                    (cursor,),
                ).fetchone()
                if cursor_row is None:
                    return []
                c_created_at = float(cursor_row["created_at"])
                c_id = str(cursor_row["id"])
                clauses.append("(created_at < ? OR (created_at = ? AND id < ?))")
                params.extend([c_created_at, c_created_at, c_id])

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                f"SELECT * FROM runs {where_sql} ORDER BY created_at DESC, id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [
            RunSummary(
                id=str(r["id"]),
                title=r["title"],
                parent_run_id=r["parent_run_id"],
                workflow_path=str(r["workflow_path"]),
                workflow_sha256=str(r["workflow_sha256"]),
                status=RunStatus(str(r["status"])),
                owner_pid=r["owner_pid"],
                cancel_requested=bool(r["cancel_requested"]),
                pinned=bool(r["pinned"]),
                created_at=float(r["created_at"]),
                started_at=r["started_at"],
                finished_at=r["finished_at"],
                error=r["error"],
            )
            for r in rows
        ]

    def resolve_run_id(self, prefix: str) -> str:
        """Resolve a unique run ID prefix, or raise RunNotFoundError / AmbiguousRunIdError."""
        cleaned = prefix.strip()
        if not cleaned:
            raise RunNotFoundError("Run ID prefix must not be empty")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM runs WHERE substr(id, 1, length(?)) = ? ORDER BY id",
                (cleaned, cleaned),
            ).fetchall()
        matches = [str(r["id"]) for r in rows]
        if not matches:
            raise RunNotFoundError(f"No run matching {prefix!r}")
        if cleaned not in matches and len(matches) > 1:
            raise AmbiguousRunIdError(cleaned, matches)
        resolved = cleaned if cleaned in matches else matches[0]
        self.recover_reset(resolved)
        return resolved

    def get_cache_entry(self, cache_key: str) -> str | None:
        """Look up result_json by cache_key. Updates last_accessed_at on hit."""
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM cache_index WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE cache_index SET last_accessed_at = ? WHERE cache_key = ?",
                (now, cache_key),
            )
            return str(row["result_json"])

    def put_cache_entry(self, cache_key: str, result_json: str) -> None:
        """Store or update a cached result_json for a cache_key."""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cache_index (cache_key, result_json, created_at, last_accessed_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                  result_json = excluded.result_json,
                  last_accessed_at = excluded.last_accessed_at
                """,
                (cache_key, result_json, now, now),
            )

    def delete_run(self, run_id: str) -> None:
        """Delete a run from SQLite (cascades to node_runs, checkpoints, stage_gates)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))

    def delete_cache_entry(self, cache_key: str) -> None:
        """Delete a cache_index row by cache_key."""
        with self._connect() as conn:
            conn.execute("DELETE FROM cache_index WHERE cache_key = ?", (cache_key,))


PATCH_APPROVAL_OPTIONS: Final[list[str]] = ["Approve Patch", "Ignore", "Reject"]
_LEGACY_PATCH_APPROVAL_OPTIONS: Final[list[str]] = ["Approve Patch", "Reject"]


def is_patch_approval_options(options: list[str] | None) -> bool:
    """Return True if *options* match current or legacy graph-patch confirmation options."""
    return options in (PATCH_APPROVAL_OPTIONS, _LEGACY_PATCH_APPROVAL_OPTIONS)


def _load_checkpoint_graph_patch(
    node_dir: Path | None,
    options: list[str] | None,
) -> GraphPatchModel | None:
    if node_dir is None or not is_patch_approval_options(options):
        return None
    from plynx_sdk.protocol import GraphPatchPayload

    try:
        payload = GraphPatchPayload.from_json((node_dir / "graph_patch.json").read_bytes())
        return GraphPatchModel.model_validate(payload.to_dict(include_schema=False))
    except (OSError, ValueError):
        return None


def _row_to_gate(row: sqlite3.Row) -> StageGateState:
    return StageGateState(
        stage_id=row["stage_id"],
        kind=row["kind"],
        occurrence_id=row["occurrence_id"],
        fields=json.loads(row["fields_json"]),
        status=row["status"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
    )


def _row_to_checkpoint(row: sqlite3.Row, *, node_dir: Path | None = None) -> CheckpointState:
    raw_opts = row["options_json"]
    options = json.loads(str(raw_opts)) if raw_opts is not None else None
    raw_questions = row["questions_json"]
    questions = (
        [CheckpointQuestionState.model_validate(q) for q in json.loads(str(raw_questions))]
        if raw_questions is not None
        else []
    )
    answer = row["answer"]
    answers = None
    if answer is not None and is_batch_checkpoint(questions):
        try:
            decoded = json.loads(str(answer))
        except json.JSONDecodeError:
            decoded = None
        answers = decoded if isinstance(decoded, dict) else None
    graph_patch = _load_checkpoint_graph_patch(node_dir, options) if answer is None else None
    return CheckpointState(
        node_id=str(row["node_id"]),
        checkpoint_id=str(row["checkpoint_id"]),
        occurrence_id=row["occurrence_id"],
        question=str(row["question"]),
        options=options,
        allow_freeform=bool(row["allow_freeform"]),
        questions=questions,
        typed=json.loads(row["typed_json"]) if row["typed_json"] else None,
        graph_patch=graph_patch,
        answer=answer,
        answers=answers,
        created_at=float(row["created_at"]),
        answered_at=row["answered_at"],
    )
