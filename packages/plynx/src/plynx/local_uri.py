"""Resolve a workflow filesystem reference without reading its contents."""

import re
import stat
from os import stat_result
from pathlib import Path
from typing import Literal

from plynx_sdk.types import path_from_file_uri, validate_local_path
from pydantic import BaseModel

_URI_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class ReviewFileChanged(ValueError):
    """A referenced file differs from the one recorded by the checkpoint."""


def file_identity(info: stat_result) -> tuple[int, int, int, int, int]:
    if not stat.S_ISREG(info.st_mode):
        raise ReviewFileChanged("The review source no longer refers to a regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class ReviewFileUri(BaseModel):
    """Filesystem identity frozen with a typed checkpoint occurrence."""

    kind: Literal["file_uri"] = "file_uri"
    uri: str
    filename: str
    media: str | None
    identity: tuple[int, int, int, int, int]

    @property
    def path(self) -> Path:
        return path_from_file_uri(self.uri)

    def check(self, info: stat_result) -> None:
        if file_identity(info) != self.identity:
            raise ReviewFileChanged(
                "The review source changed. Reopen the review with the current file."
            )


def parse_local_uri(value: object, kind: Literal["file", "directory"]) -> Path:
    """Check the text of a local reference and return the path it names.

    This neither touches the disk nor expands ``~``, so it holds on any machine.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Enter a {kind} path or an absolute file:// URI")

    path = Path(value)
    scheme = _URI_SCHEME.match(value)
    if scheme and not path.drive:
        if scheme[0].lower() != "file:":
            raise ValueError(
                f"Unsupported URI scheme '{scheme[0][:-1]}'. Use a local path or file:// URI"
            )
        return path_from_file_uri(value)
    if path.drive and not path.is_absolute():
        raise ValueError("Use an absolute drive path or a workspace-relative path")
    if path.drive.startswith("\\\\"):
        raise ValueError("Use a local or mounted drive path for a file:// URI")
    return path


def resolve_local_uri(value: object, root: Path, kind: Literal["file", "directory"]) -> str:
    """Return the canonical file URI for a path visible to this PLynx process."""
    path = parse_local_uri(value, kind)
    try:
        path = path.expanduser()
    except RuntimeError as exc:
        raise ValueError(f"Cannot resolve home directory in path: {value}") from exc

    path = root / path
    if path.drive.startswith("\\\\"):
        raise ValueError("Use a local or mounted drive path for a file:// URI")
    resolved = validate_local_path(path, kind)
    if resolved.drive.startswith("\\\\"):
        raise ValueError("Use a local or mounted drive path for a file:// URI")
    return resolved.as_uri()
