"""``saved_items()``: keep finished items of a batch operation for its next attempt.

Standard library only. The engine names one folder per hash of the operation's code, inputs and
settings. An item is finished only when its final file name exists, so a killed process leaves at
most a temporary file. Outside a PLynx run each call returns an empty temporary folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import uuid
import weakref
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO

from plynx_sdk.protocol import (
    ITEMS_CONTEXT_ENV,
    ITEMS_DIR_ENV,
    ITEMS_DIRNAME,
    ITEMS_FILENAME,
    ITEMS_OWNER_FILENAME,
)

_KEY_RE = re.compile(r"[0-9a-f]{64}")
_TEMPORARY_PREFIX = ".tmp."
_POINTER_INTERVAL = 0.5


def items_lock_path(folder: Path) -> Path:
    """Return the lock file of a shared folder. It lies beside the folder, which can be moved."""
    return folder.with_name(f"{folder.name}.lock")


def try_lock(path: Path) -> BinaryIO | None:
    """Take an exclusive file lock without waiting. Closing the handle releases it."""
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = path.open("a+b")
        except OSError:
            return None
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The previous holder can delete the file between the two steps above.
            if os.path.samestat(os.fstat(handle.fileno()), path.stat()):
                return handle
        except FileNotFoundError:
            pass
        except OSError:
            handle.close()
            return None
        handle.close()


def read_json_object(path: Path) -> dict[str, Any]:
    """Read a JSON object, or ``{}`` when the file is missing or invalid."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        # Windows cannot delete a read-only file.
        path.chmod(path.stat().st_mode | stat.S_IWUSR)
        path.unlink()


def _replace(temporary: Path, target: Path) -> None:
    try:
        os.replace(temporary, target)
    except PermissionError:
        # Windows cannot replace a read-only file.
        target.chmod(target.stat().st_mode | stat.S_IWUSR)
        os.replace(temporary, target)


def _make_readonly(path: Path) -> None:
    path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _write_json(path: Path, data: dict[str, Any], *, sync: bool = True) -> None:
    encoded = json.dumps(data).encode("utf-8")
    temporary = path.with_name(f"{_TEMPORARY_PREFIX}{uuid.uuid4().hex}")
    try:
        with temporary.open("wb") as handle:
            handle.write(encoded)
            handle.flush()
            if sync:
                os.fsync(handle.fileno())
        _replace(temporary, path)
    finally:
        _unlink(temporary)


def _previous_pointer(node_dir: Path) -> dict[str, Any]:
    """Return the ``items.json`` of the last attempt, also when a reset has archived it."""
    active = node_dir / ITEMS_FILENAME
    if active.is_file():
        return read_json_object(active)
    archived = list(node_dir.glob(f"attempts/*/{ITEMS_FILENAME}"))
    return read_json_object(max(archived, key=lambda p: p.stat().st_mtime)) if archived else {}


class SavedItems:
    """The saved items of one operation, created by ``saved_items()``. Works from any thread."""

    def __init__(
        self,
        folder: Path,
        context: dict[str, Any],
        *,
        node_dir: Path | None = None,
        lock: BinaryIO | None = None,
    ) -> None:
        self._folder = folder
        self._context = context
        self._node_dir = node_dir
        # Holding the handle holds the lock. Only the shared folder has one.
        self._shared_lock = lock
        self._mutex = threading.Lock()
        self._total: int | None = 0
        self._used: set[str] = set()
        self._pointer_written = 0.0
        self._pointer_current = True
        self._flush_scheduled = False
        self._touched = 0.0

    @staticmethod
    def key(*parts: Any) -> str:
        """Hash JSON-like ``parts`` that identify an item by its content and settings."""
        if not parts:
            raise ValueError("An item key needs at least one part")
        text = json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def __contains__(self, key: str) -> bool:
        if not (self._path(key, "json").is_file() or self._path(key, "file").is_file()):
            return False
        self._mark_used(key)
        return True

    def save_json(self, key: str, value: Any) -> Any:
        """Save a JSON value and return it as ``load_json`` will."""
        path = self._path(key, "json", other="file")
        record = self._record() | {"value": value}
        _write_json(path, record)
        self._mark_used(key, saved=True)
        return json.loads(json.dumps(value))

    def load_json(self, key: str) -> Any:
        """Return a saved JSON value. Raise ``KeyError`` when the key has none."""
        try:
            raw = self._path(key, "json").read_bytes()
        except FileNotFoundError:
            raise KeyError(key) from None
        self._mark_used(key)
        return json.loads(raw)["value"]

    def save_file(self, key: str, path: str | Path) -> None:
        """Keep a finished file.

        A file inside the node directory is hardlinked and becomes read-only, so write each item to
        its own file and do not change it afterwards. Any other file is copied.
        """
        target = self._path(key, "file", other="json")
        source = Path(path).resolve(strict=True)
        if not source.is_file():
            raise ValueError(f"Expected a file, got {str(path)!r}")
        _write_json(self._path(key, "meta"), self._record(), sync=False)
        temporary = self._folder / f"{_TEMPORARY_PREFIX}{uuid.uuid4().hex}"
        try:
            inside = self._node_dir is not None and source.is_relative_to(self._node_dir)
            if not (inside and self._link(source, temporary)):
                shutil.copyfile(source, temporary)
            with suppress(OSError), temporary.open("rb+") as handle:
                os.fsync(handle.fileno())
            _replace(temporary, target)
        finally:
            _unlink(temporary)
        if self._node_dir is not None:
            _make_readonly(target)
        self._mark_used(key, saved=True)

    def load_file(self, key: str, dest: str | Path) -> Path:
        """Place a saved file at ``dest`` and return ``dest``. The file can be read-only.

        Raise ``KeyError`` when the key has no file.
        """
        source = self._path(key, "file")
        if not source.is_file():
            raise KeyError(key)
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        _unlink(target)
        if self._link(source, target):
            _make_readonly(target)
        else:
            shutil.copyfile(source, target)
        self._mark_used(key)
        return target

    def _path(self, key: str, kind: str, *, other: str | None = None) -> Path:
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise ValueError(f"Expected a key from items.key(), got {key!r}")
        if other is not None and (self._folder / f"{key}.{other}").is_file():
            raise ValueError("This key already holds the other kind of item. Use a separate key")
        return self._folder / f"{key}.{kind}"

    def _link(self, source: Path, target: Path) -> bool:
        """Hardlink when the filesystem supports it. Outside a run, files are always copied."""
        if self._node_dir is None:
            return False
        try:
            os.link(source, target)
        except OSError:
            return False
        return True

    def _record(self) -> dict[str, Any]:
        return {name: self._context.get(name) for name in ("provider", "model")}

    def _add_total(self, total: int | None) -> None:
        with self._mutex:
            if total is None or self._total is None:
                self._total = None
            else:
                self._total += total
            self._write_pointer_locked()

    def _mark_used(self, key: str, *, saved: bool = False) -> None:
        with self._mutex:
            self._touch_locked()
            if key in self._used:
                return
            self._used.add(key)
            self._pointer_current = False
            # Finding items is quick, so those updates are grouped.
            if saved or time.monotonic() - self._pointer_written >= _POINTER_INTERVAL:
                # The count is only information. It must not fail an item that is saved.
                with suppress(OSError):
                    self._write_pointer_locked()
            else:
                self._schedule_flush_locked()

    def _schedule_flush_locked(self) -> None:
        """Write grouped updates soon. The next save can be minutes away, and a kill skips the end."""
        if self._node_dir is None or self._flush_scheduled:
            return
        timer = threading.Timer(_POINTER_INTERVAL, self._flush)
        timer.daemon = True
        # Without a free thread, the next save or the end of the operation writes the count.
        with suppress(RuntimeError):
            timer.start()
            self._flush_scheduled = True

    def _touch_locked(self) -> None:
        """Record the use. Cleanup deletes folders that were not used for some time."""
        if self._node_dir is None or time.monotonic() - self._touched < _POINTER_INTERVAL:
            return
        self._touched = time.monotonic()
        with suppress(OSError):
            os.utime(self._folder / ITEMS_OWNER_FILENAME)

    def _write_pointer_locked(self) -> None:
        if self._node_dir is None:
            return
        folder = os.path.relpath(self._folder, self._context["workspace_root"])
        _write_json(
            self._node_dir / ITEMS_FILENAME,
            {
                "schema": 1,
                "folder": Path(folder).as_posix(),
                "shared": self._shared_lock is not None,
                "hash": self._context["hash"],
                "parts": self._context["parts"],
                "total": self._total,
                "done": len(self._used),
            },
            sync=False,
        )
        self._pointer_written = time.monotonic()
        self._pointer_current = True

    def _flush(self) -> None:
        with self._mutex, suppress(OSError):
            self._flush_scheduled = False
            if not self._pointer_current:
                self._write_pointer_locked()


_lock = threading.Lock()
# The folder of this node. It stays open, with its lock, until the process exits.
_opened: dict[Path, SavedItems] = {}


def _log_changes(previous: dict[str, Any], context: dict[str, Any]) -> None:
    old, new = previous.get("parts"), context["parts"]
    if previous.get("hash") in (None, context["hash"]) or not isinstance(old, dict):
        return
    changed = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
    print(
        "Saved items: items of the earlier attempt are not reused. Changed: "
        + (", ".join(changed) or "unknown"),
        flush=True,
    )


def _open(shared: Path, context: dict[str, Any], node_dir: Path) -> SavedItems:
    folder = node_dir / ITEMS_DIRNAME
    lock = None
    # A private folder holds this node's items for the current hash. The engine removes others.
    if not folder.is_dir():
        lock = try_lock(items_lock_path(shared))
        # Another owner since the engine looked can be waiting for an answer without a process.
        owner = read_json_object(shared / ITEMS_OWNER_FILENAME).get("token")
        if lock is not None and owner == context["owner_token"]:
            folder = shared
        elif lock is not None:
            lock.close()
            lock = None
    folder.mkdir(parents=True, exist_ok=True)
    for leftover in folder.glob(f"{_TEMPORARY_PREFIX}*"):
        _unlink(leftover)
    owner_record = {name: context[name] for name in ("run_id", "node_id", "hash")}
    _write_json(folder / ITEMS_OWNER_FILENAME, owner_record | {"token": uuid.uuid4().hex})
    _log_changes(_previous_pointer(node_dir), context)
    return SavedItems(folder, context, node_dir=node_dir, lock=lock)


def finish_saved_items() -> None:
    """Write the last count. The harness calls this after the operation."""
    for items in list(_opened.values()):
        items._flush()


def saved_items(total: int | None = None) -> SavedItems:
    """Open the items saved by earlier attempts of this operation with the same code and inputs.

    Use it for many independent items that are costly to redo. ``total`` is the number of items the
    operation needs. Later calls in one operation return the same object and add their total.
    """
    raw_dir, raw_context = os.environ.get(ITEMS_DIR_ENV), os.environ.get(ITEMS_CONTEXT_ENV)
    if not raw_dir or not raw_context:
        temporary = Path(tempfile.mkdtemp(prefix="plynx-items-"))
        items = SavedItems(temporary, {})
        weakref.finalize(items, shutil.rmtree, temporary, ignore_errors=True)
        return items
    context: dict[str, Any] = json.loads(raw_context)
    node_dir = Path(context["node_dir"]).resolve()
    with _lock:
        if node_dir not in _opened:
            _opened[node_dir] = _open(Path(raw_dir), context, node_dir)
        items = _opened[node_dir]
        items._add_total(total)
    return items
