"""Run-local request order, frozen forms, and answer receipts."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from plynx.api_models import (
    CheckpointQuestionState,
    CheckpointState,
    DecisionOccurrence,
    StageGateState,
)

DECISIONS_SQL = """
CREATE TABLE decisions (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, occurrence_id TEXT NOT NULL, kind TEXT NOT NULL,
  request_json TEXT NOT NULL, outcome TEXT NOT NULL, answer_json TEXT,
  source TEXT, input_sources_json TEXT, decided_at REAL, submission_hash TEXT,
  PRIMARY KEY (run_id, sequence), UNIQUE (run_id, kind, occurrence_id)
)
"""


def fingerprint(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def record(conn: sqlite3.Connection, run_id: str, request: DecisionOccurrence) -> None:
    data = request.model_dump(
        exclude={
            "sequence",
            "occurrence_id",
            "kind",
            "outcome",
            "answer",
            "source",
            "input_sources",
            "decided_at",
        }
    )
    conn.execute(
        """INSERT INTO decisions
           (run_id, sequence, occurrence_id, kind, request_json, outcome, answer_json,
            source, input_sources_json, decided_at)
           SELECT ?, COALESCE(MAX(sequence), 0) + 1, ?, ?, ?, ?, ?, ?, ?, ?
           FROM decisions WHERE run_id = ?""",
        (
            run_id,
            request.occurrence_id,
            request.kind,
            json.dumps(data),
            request.outcome,
            json.dumps(request.answer),
            request.source,
            json.dumps(request.input_sources),
            request.decided_at,
            run_id,
        ),
    )


def checkpoint_request(cp: CheckpointState, stage_id: str | None) -> DecisionOccurrence:
    return DecisionOccurrence(
        sequence=0,
        kind="checkpoint",
        occurrence_id=cp.occurrence_id or f"{cp.node_id}.{cp.checkpoint_id}",
        node_id=cp.node_id,
        checkpoint_id=cp.checkpoint_id,
        stage_id=stage_id,
        label=cp.question,
        typed=cp.typed,
        questions=cp.questions
        or [
            CheckpointQuestionState(
                id="default",
                question=cp.question,
                options=cp.options or [],
                allow_freeform=cp.allow_freeform,
            )
        ],
        created_at=cp.created_at,
        decided_at=cp.answered_at,
        answer=cp.answers if cp.answers is not None else cp.answer,
        outcome="answered" if cp.answer is not None else "open",
    )


def gate_request(gate: StageGateState, label: str | None) -> DecisionOccurrence:
    return DecisionOccurrence(
        sequence=0,
        kind=gate.kind.value,
        occurrence_id=gate.occurrence_id,
        stage_id=gate.stage_id,
        label=label,
        fields=gate.fields,
        created_at=gate.created_at,
        decided_at=gate.decided_at,
        outcome="answered" if gate.status == "APPROVED" else "open",
        answer=True if gate.kind == "approval" and gate.status == "APPROVED" else None,
    )


def resolve(
    conn: sqlite3.Connection,
    run_id: str,
    kind: str,
    occurrence_id: str,
    decided_at: float,
    answer: Any,
    submission: Any,
    source: str | None,
    input_sources: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """UPDATE decisions SET outcome='answered', decided_at=?, answer_json=?,
        submission_hash=?, source=?, input_sources_json=?
        WHERE run_id=? AND kind=? AND occurrence_id=? AND outcome='open'""",
        (
            decided_at,
            json.dumps(answer),
            fingerprint(submission),
            source,
            json.dumps(input_sources or {}),
            run_id,
            kind,
            occurrence_id,
        ),
    )


def from_row(row: sqlite3.Row) -> DecisionOccurrence:
    return DecisionOccurrence(
        **json.loads(row["request_json"]),
        sequence=row["sequence"],
        occurrence_id=row["occurrence_id"],
        kind=row["kind"],
        outcome=row["outcome"],
        decided_at=row["decided_at"],
        answer=json.loads(row["answer_json"] or "null"),
        source=row["source"],
        input_sources=json.loads(row["input_sources_json"] or "{}"),
    )
