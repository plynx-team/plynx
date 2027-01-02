"""Run-local reset journal and the SQLite changes covered by its receipt."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from plynx_sdk.protocol import ITEMS_DIRNAME, ITEMS_FILENAME
from plynx_sdk.saved_items import read_json_object
from pydantic import BaseModel, Field

from plynx.api_models import DecisionOccurrence, NodeResetDetail, StageInputField
from plynx.store import decisions, saved_items

JOURNAL = ".node-reset.json"
ARCHIVES = "attempts"
HASH_PATTERN = r"^[0-9a-f]{64}$"
FIELDS_SQL = """
CREATE TABLE IF NOT EXISTS reset_input_fields (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, stage_id TEXT NOT NULL,
  ref TEXT NOT NULL, PRIMARY KEY (run_id, stage_id, ref)
)
"""


class ResetApplication(BaseModel):
    reset_id: str = Field(pattern=HASH_PATTERN)
    detail: NodeResetDetail
    entries: dict[str, list[str]] = Field(default_factory=dict)
    # Hash of the shared folder of saved items that each selected root used last.
    items: dict[str, Annotated[str, Field(pattern=HASH_PATTERN)]] = Field(default_factory=dict)
    input_fields: dict[str, list[str]]
    approvals: list[str]
    created_at: float

    def inventory(self, conn: sqlite3.Connection, run_id: str, run_dir: Path) -> None:
        """Capture the active entries once, including cache hits with attempt zero."""
        for nid in self.detail.affected_nodes:
            active = run_dir / "nodes" / nid
            kept = {ARCHIVES}
            if nid in self.detail.roots:
                pointer = read_json_object(active / ITEMS_FILENAME)
                if pointer.get("shared") and re.match(HASH_PATTERN, str(pointer.get("hash"))):
                    self.items[nid] = pointer["hash"]
            else:
                # Saved items stay valid while the hash of a downstream node stays the same.
                kept.add(ITEMS_DIRNAME)
            paths = (
                sorted(p for p in active.iterdir() if p.name not in kept) if active.is_dir() else []
            )
            row = conn.execute(
                "SELECT attempt, cache_hit, started_at FROM node_runs WHERE run_id=? AND node_id=?",
                (run_id, nid),
            ).fetchone()
            if row is None:
                raise ValueError(f"Missing node state for {nid!r}")
            started = row["attempt"] or row["cache_hit"] or row["started_at"] is not None
            if started or any(
                p.name not in ("inputs", "workdir") or not p.is_dir() or any(p.iterdir())
                for p in paths
            ):
                self.entries[nid] = [p.name for p in paths]

    def archive(self, run_dir: Path) -> None:
        for nid, names in self.entries.items():
            active = run_dir / "nodes" / nid
            destination = active / ARCHIVES / self.reset_id
            if (
                destination.resolve() != destination
                or not destination.is_relative_to(run_dir / "nodes")
                or Path(nid).name != nid
            ):
                raise ValueError(f"Invalid reset archive directory for {nid!r}")
            destination.mkdir(parents=True, exist_ok=True)
            for name in names:
                if Path(name).name != name or name in ("", "..", ARCHIVES):
                    raise ValueError(f"Invalid reset archive entry {name!r}")
                src, dst = active / name, destination / name
                if os.path.lexists(dst):
                    if os.path.lexists(src):
                        raise FileExistsError(f"Both active and archived entries exist for {src}")
                    continue
                src.rename(dst)

    def archive_items(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        run_dir: Path,
        items_dir: Callable[[str], Path],
    ) -> None:
        """Move the shared items of each root into its archive, unless another node uses them."""
        for nid, items_hash in self.items.items():
            destination = run_dir / "nodes" / nid / ARCHIVES / self.reset_id / ITEMS_DIRNAME
            # After a crash, a folder with this hash can already belong to a later run.
            if not destination.exists():
                saved_items.take_folder(conn, items_dir(items_hash), destination, run_id, nid)

    def commit_state(self, conn: sqlite3.Connection, run_id: str) -> None:
        roots = set(self.detail.roots)
        for nid in self.detail.affected_nodes:
            conn.execute(
                """UPDATE node_runs SET status='PENDING', attempt=0, cache_hit=0, cache_key=NULL,
                exit_code=NULL, error=NULL, warnings_json=NULL, started_at=NULL, finished_at=NULL,
                bypass_cache=CASE WHEN ? THEN 1 WHEN bypass_cache=1 AND attempt>0 THEN 2
                ELSE bypass_cache END WHERE run_id=? AND node_id=?""",
                (nid in roots, run_id, nid),
            )
            conn.execute(
                """UPDATE decisions SET outcome='superseded', decided_at=COALESCE(decided_at, ?)
                WHERE run_id=? AND kind='checkpoint' AND occurrence_id IN
                (SELECT occurrence_id FROM checkpoints WHERE run_id=? AND node_id=?)""",
                (self.created_at, run_id, run_id, nid),
            )
            conn.execute("DELETE FROM checkpoints WHERE run_id=? AND node_id=?", (run_id, nid))

        row = conn.execute(
            "SELECT run_inputs_json, input_sources_json, input_review_mode FROM runs WHERE id=?",
            (run_id,),
        ).fetchone()
        values, sources = (json.loads(row[n]) for n in ("run_inputs_json", "input_sources_json"))
        for sid, refs in self.input_fields.items():
            requested = set(refs)
            gate = conn.execute(
                "SELECT * FROM stage_gates WHERE run_id=? AND stage_id=? AND kind='input'",
                (run_id, sid),
            ).fetchone()
            if gate and gate["status"] == "WAITING":
                # The open form stays. A form saved without field descriptors shows the whole stage.
                frozen = {
                    StageInputField.model_validate(f).ref for f in json.loads(gate["fields_json"])
                }
                requested = requested - frozen if frozen else set()
            elif gate:
                self._retire_gate(conn, run_id, sid, "input")
            elif (
                row["input_review_mode"] == "review"
                and not conn.execute(
                    "SELECT 1 FROM reset_input_fields WHERE run_id=? AND stage_id=?", (run_id, sid)
                ).fetchone()
            ):
                # A stage that was never reached will ask for every field.
                continue
            conn.executemany(
                "INSERT OR IGNORE INTO reset_input_fields VALUES (?, ?, ?)",
                [(run_id, sid, ref) for ref in sorted(requested)],
            )
        values.update(self.detail.overrides)
        sources.update(self.detail.override_sources)
        for sid in self.approvals:
            self._retire_gate(conn, run_id, sid, "approval")
        conn.execute(
            """UPDATE runs SET status='PENDING', finished_at=NULL, error=NULL, cancel_requested=0,
            run_inputs_json=?, input_sources_json=? WHERE id=?""",
            (json.dumps(values), json.dumps(sources), run_id),
        )
        receipt = DecisionOccurrence(
            sequence=0,
            kind="node_reset",
            occurrence_id=self.reset_id,
            reset=self.detail,
            outcome="applied",
            created_at=self.created_at,
            decided_at=self.created_at,
        )
        decisions.record(conn, run_id, receipt)

    def _retire_gate(self, conn: sqlite3.Connection, run_id: str, sid: str, kind: str) -> None:
        conn.execute(
            """UPDATE decisions SET outcome='superseded', decided_at=COALESCE(decided_at, ?)
            WHERE run_id=? AND kind=? AND occurrence_id=(
                SELECT occurrence_id FROM stage_gates WHERE run_id=? AND stage_id=? AND kind=?)""",
            (self.created_at, run_id, kind, run_id, sid, kind),
        )
        conn.execute(
            "DELETE FROM stage_gates WHERE run_id=? AND stage_id=? AND kind=?", (run_id, sid, kind)
        )
