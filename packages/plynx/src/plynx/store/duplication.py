"""Stage the files and copy the active records of an idle run."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sqlite3
import stat
from pathlib import Path
from typing import TYPE_CHECKING, Any

from plynx_sdk.agent import AGENT_TURNS_FILENAME, load_agent_turns, save_agent_turns
from plynx_sdk.protocol import PROGRESS_FILENAME, ResultManifest

from plynx.api_models import DecisionOccurrence, NodeStatus, RunState, RunStatusData
from plynx.store import decisions
from plynx.store.event_log import EventLog
from plynx.store.node_reset import ARCHIVES

if TYPE_CHECKING:
    from plynx.cas.blob_store import BlobStore

INHERITED_SNAPSHOT = ".workflow.inherited.yaml"


def _copy_workdir(source: Path, dest: Path, *, agent: bool) -> None:
    """Copy scratch files and rebase links within this node's inputs and work directory."""
    generated = {"turn_prompt.md", "turn_output.json", "turn_schema.json", "turn_schema.codex.json"}

    def fail(error: OSError) -> None:
        raise error

    for directory, dirs, files in os.walk(source, onerror=fail):
        folder = Path(directory)
        out = dest / folder.relative_to(source)
        out.mkdir(parents=True)
        for name in dirs + files:
            path = folder / name
            if agent and folder == source and name in generated:
                continue
            if path.is_symlink():
                target = path.resolve()
                if not (
                    target.is_relative_to(source) or target.is_relative_to(source.parent / "inputs")
                ):
                    raise ValueError(f"Work file {path} links outside the node's replay files")
                (out / name).symlink_to(
                    os.path.relpath(target, folder), target_is_directory=path.is_dir()
                )
            elif path.is_file():
                shutil.copy2(path, out / name)
                # A read-only link to a saved item becomes a separate copy that a retry can replace.
                (out / name).chmod(path.stat().st_mode | stat.S_IWUSR)


def _stage_node(src: Path, dst: Path, status: NodeStatus, child_id: str, blobs: BlobStore) -> None:
    names = ["inputs.json", "graph_patch.applied.json", "repair_replay.json"]
    agent = (src / AGENT_TURNS_FILENAME).is_file()
    if status == NodeStatus.SUCCESS:
        # Resume treats an unreadable result as runnable, even for an external write.
        raw = (src / "result.json").read_bytes()
        result = ResultManifest.from_json(raw)
        if result.status != "SUCCESS" or not blobs.has_result_outputs(result):
            raise ValueError(f"Completed output unavailable for {src.name}")
        (dst / "result.json").write_bytes(raw)
    else:
        # Pending patch approval may still refer to an output in workdir.
        names.extend(("outputs.json", "graph_patch.json", "checkpoint.json", "result.json"))
        names.append(PROGRESS_FILENAME)
        if (src / "workdir").is_dir():
            _copy_workdir(src / "workdir", dst / "workdir", agent=agent)
    for name in names:
        if (src / name).is_file():
            shutil.copyfile(src / name, dst / name)
    for archived in (src / ARCHIVES).glob("*/graph_patch.applied.json"):
        copied = dst / archived.relative_to(src)
        copied.parent.mkdir(parents=True)
        shutil.copyfile(archived, copied)
    context = src / "stage_context.json"
    if context.is_file():
        stage = json.loads(context.read_bytes())
        stage["run_id"] = child_id
        (dst / context.name).write_text(
            json.dumps(stage, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    if agent:
        turns = load_agent_turns(src)
        for turn in turns.turns:
            turn.session_id = None
        save_agent_turns(dst, turns)


def stage_files(
    source: Path,
    staging: Path,
    child_id: str,
    state: RunState,
    accepted: bytes,
    created_at: float,
    blobs: BlobStore,
) -> None:
    staging.mkdir()
    for name in ("workflow.snapshot.yaml", ".workflow.accepted.yaml", INHERITED_SNAPSHOT):
        (staging / name).write_bytes(accepted)
    for name in (".workflow.baseline.yaml", "layout.snapshot.json"):
        if (source / name).is_file():
            shutil.copyfile(source / name, staging / name)
    manifest = json.loads((source / "run_manifest.json").read_bytes())
    manifest.update(
        run_id=child_id,
        title=None,
        parent_run_id=state.id,
        created_at=created_at,
        workflow_sha256=state.workflow_sha256,
        run_inputs=state.run_inputs,
        input_sources=state.input_sources,
        input_review_mode=state.input_review_mode,
    )
    (staging / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    # Validators use prior operation logs to diagnose failed or anomalous results.
    if (source / "logs").is_dir():
        shutil.copytree(source / "logs", staging / "logs")
    else:
        (staging / "logs").mkdir()
    for nid, node in state.nodes.items():
        src = source / "nodes" / nid
        dst = staging / "nodes" / nid
        dst.mkdir(parents=True)
        if (src / "inputs").is_dir():
            shutil.copytree(src / "inputs", dst / "inputs")
        _stage_node(src, dst, node.status, child_id, blobs)
    EventLog(staging / "events.jsonl").append(
        "run_status", RunStatusData(run_id=child_id, status=state.status), ts=created_at
    )


def _insert_copy(conn: sqlite3.Connection, table: str, row: sqlite3.Row, **changes: Any) -> None:
    values = dict(row) | changes
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values()))


def copy_records(
    conn: sqlite3.Connection, parent_id: str, child_id: str, created_at: float
) -> None:
    conn.execute(
        """INSERT INTO runs (id, parent_run_id, workflow_path, workflow_sha256, status, error,
            run_inputs_json, input_review_mode, input_sources_json, created_at, finished_at)
        SELECT ?, id, workflow_path, workflow_sha256, status, error,
            run_inputs_json, input_review_mode, input_sources_json, ?,
            CASE WHEN status IN ('SUCCESS','FAILED','CANCELED') THEN ? END
        FROM runs WHERE id=?""",
        (child_id, created_at, created_at, parent_id),
    )
    decisions.record(
        conn,
        child_id,
        DecisionOccurrence(
            sequence=0,
            kind="duplicated_from",
            occurrence_id=secrets.token_hex(16),
            label=f"Duplicated from {parent_id}",
            outcome="applied",
            created_at=created_at,
            decided_at=created_at,
        ),
    )
    occurrences: dict[tuple[str, str], str] = {}
    for table in ("node_runs", "reset_input_fields", "checkpoints", "stage_gates"):
        for row in conn.execute(
            f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (parent_id,)
        ):
            changes = {"run_id": child_id}
            if table in ("checkpoints", "stage_gates"):
                kind = "checkpoint" if table == "checkpoints" else row["kind"]
                fresh_id = secrets.token_hex(16)
                occurrences[kind, row["occurrence_id"]] = fresh_id
                changes["occurrence_id"] = fresh_id
            _insert_copy(conn, table, row, **changes)
    # A reset can retire the active approval while its accepted patch remains effective.
    for patch in conn.execute(
        "SELECT occurrence_id FROM decisions WHERE run_id=? AND kind='dag_changed' AND source='approval'",
        (parent_id,),
    ):
        occurrences.setdefault(("checkpoint", patch[0]), secrets.token_hex(16))
    sequence = 1
    for row in conn.execute(
        "SELECT * FROM decisions WHERE run_id=? ORDER BY sequence", (parent_id,)
    ):
        kind, old_id = row["kind"], row["occurrence_id"]
        if kind == "dag_changed":
            fresh = (
                occurrences["checkpoint", old_id]
                if row["source"] == "approval"
                else secrets.token_hex(16)
            )
        elif (kind, old_id) in occurrences:
            fresh = occurrences[kind, old_id]
        else:
            continue
        sequence += 1
        _insert_copy(
            conn,
            "decisions",
            row,
            run_id=child_id,
            sequence=sequence,
            occurrence_id=fresh,
        )
