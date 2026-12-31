"""Garbage collection and clean command (PROTOCOL.md sections 10 & 11, PLAN.md task 3.7)."""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from plynx_sdk.protocol import (
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    ResultDirectoryValue,
    ResultFileValue,
    ResultManifest,
)

from plynx.cas.blob_store import BlobStore, unlink_readonly
from plynx.cas.items import DEFAULT_CLEAN_DAYS, LinkedSizes, delete_abandoned_items, files_in
from plynx.cas.materialize import safe_rmtree
from plynx.store.node_reset import ARCHIVES
from plynx.store.run_store import RunStore

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass
class CleanResult:
    """Summary of clean execution."""

    runs_deleted: int = 0
    cache_entries_deleted: int = 0
    blobs_deleted: int = 0
    item_folders_deleted: int = 0
    # Space freed on disk. Data with a remaining hardlink frees nothing.
    bytes_reclaimed: int = 0
    dry_run: bool = False


def _extract_shas_from_result_json(raw_json: str) -> Iterable[str]:
    """Parse a result_json string and yield all referenced blob sha256 hashes."""
    try:
        manifest = ResultManifest.from_json(raw_json)
        for out in manifest.outputs.values():
            if isinstance(out, ResultFileValue):
                yield out.sha256
            elif isinstance(out, ResultDirectoryValue):
                for entry in out.entries:
                    yield entry.sha256
    except Exception:
        pass


def _collect_node_dir_referenced_shas(node_dir: Path) -> set[str]:
    # Reset renames active entries into an immutable archive. Read the source
    # before listing destinations so a concurrent rename cannot hide a manifest.
    referenced = _collect_attempt_shas(node_dir)
    archives = node_dir / ARCHIVES
    if archives.is_dir():
        for attempt in archives.iterdir():
            if attempt.is_dir():
                referenced.update(_collect_attempt_shas(attempt))
    return referenced


def _collect_attempt_shas(node_dir: Path) -> set[str]:
    """Collect blob sha256 hashes referenced by ``result.json`` and ``inputs.json``."""
    referenced: set[str] = set()
    res_file = node_dir / "result.json"
    if res_file.is_file():
        with contextlib.suppress(Exception):
            text = res_file.read_text(encoding="utf-8")
            for sha in _extract_shas_from_result_json(text):
                referenced.add(sha)
    inp_file = node_dir / "inputs.json"
    if inp_file.is_file():
        with contextlib.suppress(Exception):
            inp_manifest = InputsManifest.from_json(inp_file.read_bytes())
            for inp_val in inp_manifest.inputs.values():
                if isinstance(inp_val, InputFileValue):
                    referenced.add(inp_val.sha256)
                elif isinstance(inp_val, InputDirectoryValue) and inp_val.entries:
                    for entry in inp_val.entries:
                        referenced.add(entry.sha256)
    return referenced


def clean(
    workspace_root: Path,
    *,
    days: int = DEFAULT_CLEAN_DAYS,
    dry_run: bool = False,
    store: RunStore | None = None,
    blob_store: BlobStore | None = None,
) -> CleanResult:
    """Delete old runs, stale cache entries, abandoned saved items and unreferenced blobs."""
    if days < 0:
        raise ValueError(f"days must be non-negative, got {days}")

    active_store = store or RunStore(workspace_root)
    active_blob_store = blob_store or BlobStore.from_workspace(workspace_root)
    cutoff_ts = time.time() - (days * 86400.0)
    sizes = LinkedSizes()
    bytes_reclaimed = 0

    # A reset can claim an old terminal run before it becomes PENDING.
    expired = """pinned=0 AND owner_token IS NULL AND owner_kind IS NOT 'reset' AND handoff_token IS NULL
                 AND status NOT IN ('RUNNING','WAITING_FOR_USER','PENDING') AND created_at < ?"""
    with active_store._connect() as conn:
        expired_ids = [
            row[0] for row in conn.execute(f"SELECT id FROM runs WHERE {expired}", (cutoff_ts,))
        ]
        deleted_ids: set[str] = set()
        for rid in expired_ids:
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                f"SELECT 1 FROM runs WHERE id=? AND {expired}", (rid, cutoff_ts)
            ).fetchone():
                run_dir = active_store.run_dir(rid)
                bytes_reclaimed += sum(sizes.remove(path) for path in files_in(run_dir))
                if not dry_run:
                    if run_dir.exists():
                        safe_rmtree(run_dir)
                    conn.execute("DELETE FROM runs WHERE id=?", (rid,))
                deleted_ids.add(rid)
            conn.commit()

    # 2. Identify stale cache_index rows (older than cutoff_ts)
    stale_cache_keys: list[str] = []
    with active_store._connect() as conn:
        c_rows = conn.execute(
            "SELECT cache_key FROM cache_index WHERE last_accessed_at < ?",
            (cutoff_ts,),
        ).fetchall()
        stale_cache_keys = [str(r["cache_key"]) for r in c_rows]

    cache_entries_deleted = len(stale_cache_keys)
    if not dry_run:
        for key in stale_cache_keys:
            active_store.delete_cache_entry(key)

    # 3. Mark phase: collect all referenced blob sha256 hashes
    referenced_shas: set[str] = set()

    # Mark from surviving cache_index rows (i.e. not stale)
    with active_store._connect() as conn:
        surviving_cache = conn.execute(
            "SELECT result_json FROM cache_index WHERE last_accessed_at >= ?",
            (cutoff_ts,),
        ).fetchall()
        for r in surviving_cache:
            for sha in _extract_shas_from_result_json(str(r["result_json"])):
                referenced_shas.add(sha)

    with active_store._connect() as conn:
        surviving_run_ids = {row[0] for row in conn.execute("SELECT id FROM runs")} - deleted_ids

    if active_store.runs_dir.is_dir():
        for run_dir in active_store.runs_dir.iterdir():
            if not run_dir.is_dir():
                continue
            if run_dir.name not in surviving_run_ids:
                continue
            nodes_dir = run_dir / "nodes"
            if not nodes_dir.is_dir():
                continue
            for node_dir in nodes_dir.iterdir():
                if not node_dir.is_dir():
                    continue
                referenced_shas.update(_collect_node_dir_referenced_shas(node_dir))

    # 4. Delete abandoned saved items
    item_folders_deleted, items_bytes = delete_abandoned_items(
        active_store, days=days, sizes=sizes, dry_run=dry_run, deleted_runs=deleted_ids
    )
    bytes_reclaimed += items_bytes

    # 5. Sweep phase: delete unreferenced blobs
    blobs_deleted = 0

    if active_blob_store.blobs_dir.is_dir():
        for prefix_dir in sorted(active_blob_store.blobs_dir.iterdir()):
            if not prefix_dir.is_dir():
                continue
            for blob_file in sorted(prefix_dir.iterdir()):
                if not blob_file.is_file():
                    continue
                sha = blob_file.name
                if sha not in referenced_shas:
                    blobs_deleted += 1
                    bytes_reclaimed += sizes.remove(blob_file)
                    if not dry_run:
                        unlink_readonly(blob_file)

            if not dry_run:
                with contextlib.suppress(OSError):
                    prefix_dir.rmdir()

    return CleanResult(
        runs_deleted=len(deleted_ids),
        cache_entries_deleted=cache_entries_deleted,
        blobs_deleted=blobs_deleted,
        item_folders_deleted=item_folders_deleted,
        bytes_reclaimed=bytes_reclaimed,
        dry_run=dry_run,
    )
