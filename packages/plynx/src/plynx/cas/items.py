"""Cleanup of the folders that ``plynx_sdk.saved_items`` writes (PROTOCOL.md section 5)."""

from __future__ import annotations

import contextlib
import os
import re
import time
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

from plynx_sdk.protocol import ITEMS_DIRNAME, ITEMS_FILENAME, ITEMS_OWNER_FILENAME
from plynx_sdk.saved_items import items_lock_path, read_json_object, try_lock

from plynx.cas.materialize import safe_rmtree
from plynx.store import saved_items
from plynx.store.run_store import RunStore

DEFAULT_CLEAN_DAYS = 14
# A deletion that a crash interrupted.
_DELETED_SUFFIX = ".deleted"
_FOLDER_RE = re.compile(rf"([0-9a-f]{{64}})(?:{re.escape(_DELETED_SUFFIX)})?")


def files_in(folder: Path) -> Iterator[Path]:
    """Yield the files below ``folder`` without following links."""
    for directory, _, names in os.walk(folder):
        for name in names:
            yield Path(directory) / name


class LinkedSizes:
    """Sizes of files on disk, where hardlinked data counts once and goes with its last link."""

    def __init__(self) -> None:
        self._links: dict[tuple[int, int], int] = {}

    def add(self, path: Path) -> int:
        """Count only added links from now on. Return the size of data that was not counted."""
        info = path.lstat()
        if info.st_nlink <= 1:
            return info.st_size
        key = (info.st_dev, info.st_ino)
        self._links[key] = self._links.get(key, 0) + 1
        return info.st_size if self._links[key] == 1 else 0

    def is_last(self, path: Path) -> bool:
        """Return whether removing ``path`` frees its data."""
        info = path.lstat()
        return self._links.get((info.st_dev, info.st_ino), info.st_nlink) <= 1

    def remove(self, path: Path) -> int:
        """Return the size that removing ``path`` frees. Call it before the removal.

        Without ``add``, every link on disk counts.
        """
        try:
            info = path.lstat()
        except FileNotFoundError:
            return 0
        key = (info.st_dev, info.st_ino)
        left = self._links.pop(key, info.st_nlink) - 1
        if left <= 0:
            return info.st_size
        self._links[key] = left
        return 0


@dataclass(frozen=True)
class ItemsFolder:
    """A shared folder of saved items and the time of its last use."""

    path: Path
    last_used: float


def _last_used(folder: Path) -> float:
    if folder.name.endswith(_DELETED_SUFFIX):
        return 0.0
    # Saving changes the folder. Opening and loading touch the owner file.
    times = [folder.stat().st_mtime]
    with contextlib.suppress(FileNotFoundError):
        times.append((folder / ITEMS_OWNER_FILENAME).stat().st_mtime)
    return max(times)


def items_folders(store: RunStore) -> list[ItemsFolder]:
    """Return the shared folders of saved items, least recently used first."""
    parent = store.items_dir("")
    if not parent.is_dir():
        return []
    folders = []
    for path in parent.iterdir():
        if _FOLDER_RE.fullmatch(path.name) and path.is_dir() and not path.is_symlink():
            with contextlib.suppress(FileNotFoundError):
                folders.append(ItemsFolder(path, _last_used(path)))
    return sorted(folders, key=lambda folder: (folder.last_used, folder.path.name))


def delete_items_folder(
    store: RunStore,
    folder: ItemsFolder,
    sizes: LinkedSizes,
    *,
    dry_run: bool = False,
    owner: tuple[str, str] | None = None,
    deleted_runs: Collection[str] = (),
) -> int | None:
    """Delete a folder that nobody uses. Return the freed bytes, or ``None`` when it is kept.

    With ``owner``, the folder must also belong to this ``(run_id, node_id)``. ``deleted_runs``
    names runs that a dry run would have deleted before.
    """
    path = folder.path
    match = _FOLDER_RE.fullmatch(path.name)
    assert match is not None
    lock_path = items_lock_path(path.with_name(match[1]))

    def _is_free() -> bool:
        with store._connect() as conn:
            if saved_items.is_needed(conn, path, deleted_runs):
                return False
        return owner is None or saved_items.read_owner(path) == owner

    # Look before taking the lock, because an operation that starts now would not get it.
    if not _is_free():
        return None
    lock = None
    if not dry_run or lock_path.exists():
        lock = try_lock(lock_path)
        if lock is None:
            return None
    try:
        # The folder can have been used since it was listed.
        if _last_used(path) != folder.last_used or not _is_free():
            return None
        doomed = path
        if not dry_run:
            doomed = path.with_name(f"{match[1]}{_DELETED_SUFFIX}")
            if doomed != path:
                safe_rmtree(doomed)
                # Windows refuses this while a file is open, so the folder stays complete.
                path.rename(doomed)
        freed = sum(sizes.remove(file) for file in files_in(doomed))
        if not dry_run:
            # The next cleanup removes what is left after an error.
            with contextlib.suppress(OSError):
                safe_rmtree(doomed)
            # Windows keeps the open file. It is empty and is used again.
            with contextlib.suppress(OSError):
                lock_path.unlink(missing_ok=True)
        return freed
    except OSError:
        return None
    finally:
        if lock is not None:
            lock.close()


def delete_abandoned_items(
    store: RunStore,
    *,
    days: float = DEFAULT_CLEAN_DAYS,
    sizes: LinkedSizes | None = None,
    dry_run: bool = False,
    deleted_runs: Collection[str] = (),
) -> tuple[int, int]:
    """Delete folders unused for ``days``. Return their number and the freed bytes."""
    cutoff = time.time() - days * 86400.0
    sizes = sizes or LinkedSizes()
    count = freed = 0
    for folder in items_folders(store):
        if folder.last_used >= cutoff:
            break
        result = delete_items_folder(
            store, folder, sizes, dry_run=dry_run, deleted_runs=deleted_runs
        )
        if result is not None:
            count += 1
            freed += result
    return count, freed


def delete_finished_items(
    store: RunStore, node_dir: Path, run_id: str, node_id: str, items_hash: str
) -> None:
    """Delete the items of a node whose result is in the node cache.

    A partial result keeps them, because a new run asks again. Without a total, nobody knows
    whether the result is partial.
    """
    pointer = read_json_object(node_dir / ITEMS_FILENAME)
    done, total = pointer.get("done"), pointer.get("total")
    if pointer.get("hash") != items_hash or not isinstance(done, int):
        return
    if not isinstance(total, int) or done < total:
        return
    with contextlib.suppress(OSError):
        if pointer.get("shared"):
            path = store.items_dir(items_hash)
            folder = ItemsFolder(path, _last_used(path))
            delete_items_folder(store, folder, LinkedSizes(), owner=(run_id, node_id))
        else:
            safe_rmtree(node_dir / ITEMS_DIRNAME)
