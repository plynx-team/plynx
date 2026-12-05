"""Atomic writes for workspace files."""

import os
import tempfile
from pathlib import Path


def atomic_write_bytes(target: Path, data: bytes, *, create_parent: bool = True) -> None:
    """Atomically write ``data`` to ``target`` via a temporary file and ``os.replace``."""
    if create_parent:
        target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(target: Path, text: str, *, create_parent: bool = True) -> None:
    """Atomically write UTF-8 ``text`` (with ``\\n`` newlines and no BOM) to ``target``."""
    normalized = text.replace("\r\n", "\n")
    atomic_write_bytes(target, normalized.encode("utf-8"), create_parent=create_parent)
