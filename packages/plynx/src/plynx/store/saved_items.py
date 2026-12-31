"""Ownership of the shared folders that ``plynx_sdk.saved_items`` writes."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection
from pathlib import Path

from plynx_sdk.protocol import ITEMS_OWNER_FILENAME
from plynx_sdk.saved_items import items_lock_path, read_json_object, try_lock

from plynx.api_models import NodeStatus, RunStatus

# A waiting node has no process that could hold the lock.
_ACTIVE = (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT, NodeStatus.WAITING_FOR_USER)
# Matches no owner, so the helper uses a private folder.
IN_USE = ""


def owner_token(conn: sqlite3.Connection, folder: Path, run_id: str, node_id: str) -> str | None:
    """Return the token of an owner that ``node_id`` can replace.

    The result is ``None`` for a folder without an owner and ``IN_USE`` when another node uses it.
    """
    owner = read_json_object(folder / ITEMS_OWNER_FILENAME)
    if not owner:
        return None
    other = (owner.get("run_id"), owner.get("node_id"))
    if other != (run_id, node_id):
        row = conn.execute(
            "SELECT status FROM node_runs WHERE run_id=? AND node_id=?", other
        ).fetchone()
        if row and row["status"] in _ACTIVE:
            return IN_USE
    token = owner.get("token")
    return token if isinstance(token, str) else IN_USE


def read_owner(folder: Path) -> tuple[str, str]:
    """Return the run and node ID of the owner. They are empty when the folder has none."""
    owner = read_json_object(folder / ITEMS_OWNER_FILENAME)
    return str(owner.get("run_id", "")), str(owner.get("node_id", ""))


def is_needed(conn: sqlite3.Connection, folder: Path, deleted_runs: Collection[str] = ()) -> bool:
    """Return whether the owner uses the folder or is about to continue with it."""
    run_id, node_id = read_owner(folder)
    if run_id in deleted_runs:
        return False
    row = conn.execute(
        """SELECT node_runs.status, runs.status AS run_status FROM node_runs
        JOIN runs ON runs.id = node_runs.run_id WHERE run_id=? AND node_id=?""",
        (run_id, node_id),
    ).fetchone()
    if row is None:
        return False
    resumed = row["run_status"] in (RunStatus.RUNNING, RunStatus.WAITING_FOR_USER)
    return row["status"] in _ACTIVE or (row["status"] == NodeStatus.PENDING and resumed)


def take_folder(
    conn: sqlite3.Connection, folder: Path, destination: Path, run_id: str, node_id: str
) -> bool:
    """Move an unused folder to ``destination``. Return whether it was moved."""
    if not folder.is_dir():
        return False
    lock_path = items_lock_path(folder)
    lock = try_lock(lock_path)
    if lock is None:
        return False
    try:
        if owner_token(conn, folder, run_id, node_id) == IN_USE:
            return False
        destination.parent.mkdir(parents=True, exist_ok=True)
        folder.rename(destination)
        # Windows keeps the open file. It is empty and is used again.
        lock_path.unlink(missing_ok=True)
    except OSError:
        return not folder.exists()
    finally:
        lock.close()
    return True
