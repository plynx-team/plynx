"""File journal and transactional state changes for resetting attempts."""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from plynx._files import atomic_write_text
from plynx.api_models import (
    DecisionOccurrence,
    ResetReceipt,
    RunStatus,
    RunStatusData,
    StageGateKind,
    StageInputField,
)
from plynx.store import decisions

if TYPE_CHECKING:
    from plynx.store.run_store import RunStore

ARCHIVES = ".attempts"


class ResetJournal(BaseModel):
    receipt: ResetReceipt
    source: str
    entries: dict[str, list[str]]
    legacy_fields: dict[str, list[StageInputField]] = Field(default_factory=dict)


def journal_path(store: RunStore, run_id: str) -> Path:
    return store.run_dir(run_id) / ".reset-application.json"


def pending_reset(store: RunStore, run_id: str) -> ResetJournal | None:
    path = journal_path(store, run_id)
    return ResetJournal.model_validate_json(path.read_bytes()) if path.is_file() else None


def start_reset(
    store: RunStore,
    receipt: ResetReceipt,
    source: str,
    legacy_fields: dict[str, list[StageInputField]],
) -> ResetJournal:
    entries = {}
    for node_id in (*receipt.plan.roots, *receipt.plan.downstream, *receipt.plan.validators):
        node_dir = store.node_dir(receipt.run_id, node_id)
        if node_dir.is_dir():
            names = sorted(entry.name for entry in node_dir.iterdir() if entry.name != ARCHIVES)
            if names:
                entries[node_id] = names
    journal = ResetJournal(
        receipt=receipt, source=source, entries=entries, legacy_fields=legacy_fields
    )
    atomic_write_text(journal_path(store, receipt.run_id), journal.model_dump_json())
    return journal


def apply_reset(store: RunStore, journal: ResetJournal, token: str) -> None:
    """Replay moves, commit the reset, then publish its notification under the claim."""
    from plynx.store.run_store import ResetCacheMode, RunOwnershipError

    receipt = journal.receipt
    plan = receipt.plan
    run_id = receipt.run_id
    now = time.time()
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            "SELECT * FROM runs WHERE id=? AND owner_token=?", (run_id, token)
        ).fetchone()
        if run is None:
            raise RunOwnershipError(f"Lost reset claim for run {run_id!r}")
        committed = conn.execute(
            "SELECT 1 FROM decisions WHERE run_id=? AND kind='node_reset' AND occurrence_id=?",
            (run_id, receipt.reset_id),
        ).fetchone()
        if not committed:
            for node_id, names in journal.entries.items():
                node_dir = store.node_dir(run_id, node_id)
                archive = node_dir / ARCHIVES / receipt.reset_id
                archive.mkdir(parents=True, exist_ok=True)
                for name in names:
                    target = archive / name
                    if not os.path.lexists(target):
                        os.replace(node_dir / name, target)

            values = json.loads(run["run_inputs_json"])
            sources = json.loads(run["input_sources_json"])
            for fields in plan.stage_inputs.values():
                for field in fields:
                    values.pop(field.ref[1:], None)
                    sources.pop(field.ref[1:], None)
            conn.execute(
                """UPDATE runs SET status='PENDING', finished_at=NULL, error=NULL,
                   cancel_requested=0, run_inputs_json=?, input_sources_json=? WHERE id=?""",
                (json.dumps(values), json.dumps(sources), run_id),
            )
            store._write_run_manifest_inputs(run_id, values, sources)

            for node_id in dict.fromkeys((*plan.roots, *plan.downstream, *plan.validators)):
                conn.execute(
                    """UPDATE node_runs SET status='PENDING', cache_hit=0, cache_key=NULL,
                       exit_code=NULL, error=NULL, warnings_json=NULL, started_at=NULL,
                       finished_at=NULL, reset_cache_mode=CASE WHEN reset_cache_mode=? THEN reset_cache_mode ELSE ? END
                       WHERE run_id=? AND node_id=?""",
                    (
                        ResetCacheMode.BYPASS,
                        ResetCacheMode.BYPASS
                        if node_id in plan.roots or node_id in plan.validators
                        else ResetCacheMode.LOOKUP,
                        run_id,
                        node_id,
                    ),
                )
                conn.execute(
                    """UPDATE decisions SET outcome='superseded', decided_at=COALESCE(decided_at, ?)
                       WHERE run_id=? AND kind='checkpoint' AND outcome IN ('open','answered')
                       AND occurrence_id IN (
                           SELECT occurrence_id FROM checkpoints WHERE run_id=? AND node_id=?)""",
                    (now, run_id, run_id, node_id),
                )
                conn.execute(
                    "DELETE FROM checkpoints WHERE run_id=? AND node_id=?", (run_id, node_id)
                )

            for sid in plan.approvals:
                store._retire_gate(conn, run_id, sid, StageGateKind.APPROVAL, now)
            for sid, fields in plan.stage_inputs.items():
                store._reset_stage_input_gate(
                    conn, run_id, sid, fields, now, journal.legacy_fields.get(sid, [])
                )
            decisions.record(
                conn,
                run_id,
                DecisionOccurrence(
                    sequence=0,
                    occurrence_id=receipt.reset_id,
                    kind="node_reset",
                    label=f"Reset {', '.join(plan.roots)}",
                    reset=plan,
                    outcome="applied",
                    source=journal.source,
                    created_at=now,
                    decided_at=now,
                ),
            )
        conn.commit()

    event_log = store.event_log(run_id)
    if not committed or not any(
        event.type == "run_status" and event.data.reset_id == receipt.reset_id
        for event in event_log.read_after()
    ):
        event_log.append(
            "run_status",
            RunStatusData(run_id=run_id, status=RunStatus.PENDING, reset_id=receipt.reset_id),
        )
    journal_path(store, run_id).unlink()


def recover_reset(store: RunStore, run_id: str) -> None:
    """Finish a reset left by an interrupted caller while the file lock is held."""
    journal = pending_reset(store, run_id)
    if journal is None:
        return
    token = f"reset:{secrets.token_hex(16)}"
    try:
        if not store.acquire_claim(run_id, token):
            from plynx.store.run_store import RunOwnershipError

            raise RunOwnershipError(f"Run {run_id!r} is still owned by a scheduler")
        apply_reset(store, journal, token)
    finally:
        store.release_claim(run_id, token)
