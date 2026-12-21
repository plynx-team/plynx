"""Resolve a workflow filesystem reference without reading its contents."""

import re
from pathlib import Path
from typing import Literal

from plynx_sdk.types import path_from_file_uri, validate_local_path

_URI_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def resolve_local_uri(value: object, root: Path, kind: Literal["file", "directory"]) -> str:
    """Return the canonical file URI for a path visible to this PLynx process."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Enter a {kind} path or an absolute file:// URI")

    path = Path(value)
    scheme = _URI_SCHEME.match(value)
    if scheme and not path.drive:
        if scheme[0].lower() != "file:":
            raise ValueError(
                f"Unsupported URI scheme '{scheme[0][:-1]}'. Use a local path or file:// URI"
            )
        path = path_from_file_uri(value)
    else:
        try:
            path = path.expanduser()
        except RuntimeError as exc:
            raise ValueError(f"Cannot resolve home directory in path: {value}") from exc
        if path.drive and not path.is_absolute():
            raise ValueError("Use an absolute drive path or a workspace-relative path")

    path = root / path
    if path.drive.startswith("\\\\"):
        raise ValueError("Use a local or mounted drive path for a file:// URI")
    resolved = validate_local_path(path, kind)
    if resolved.drive.startswith("\\\\"):
        raise ValueError("Use a local or mounted drive path for a file:// URI")
    return resolved.as_uri()
