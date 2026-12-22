"""Port annotation markers, ``Directory``, and semantic media aliases (PROTOCOL.md section 3).

Standard library only.
"""

from __future__ import annotations

import math
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final, Literal
from urllib.parse import urlsplit
from urllib.request import url2pathname


@dataclass(frozen=True)
class Media:
    """MIME type annotation marker for file and URL ports."""

    mime: str

    def __post_init__(self) -> None:
        if not isinstance(self.mime, str) or not self.mime.strip():
            raise ValueError("Media.mime must be a non-empty string")


@dataclass(frozen=True)
class Range:
    """Numeric bounds annotation marker for ``Annotated[int | float, Range(min, max)]``."""

    min: int | float
    max: int | float
    step: int | float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.min, bool) or not isinstance(self.min, (int, float)):
            raise ValueError("Range.min must be a number")
        if isinstance(self.max, bool) or not isinstance(self.max, (int, float)):
            raise ValueError("Range.max must be a number")
        if not (math.isfinite(float(self.min)) and math.isfinite(float(self.max))):
            raise ValueError("Range bounds must be finite numbers")
        if self.min > self.max:
            raise ValueError(f"Range.min ({self.min}) cannot exceed Range.max ({self.max})")
        if self.step is not None:
            if isinstance(self.step, bool) or not isinstance(self.step, (int, float)):
                raise ValueError("Range.step must be a number")
            if not math.isfinite(float(self.step)) or self.step <= 0:
                raise ValueError("Range.step must be a positive finite number")


@dataclass(frozen=True)
class DirectoryMarker:
    """Internal annotation marker distinguishing ``Directory`` from ``Path`` at runtime."""


Directory = Annotated[Path, DirectoryMarker()]

PdfFile = Annotated[Path, Media("application/pdf")]
AudioWav = Annotated[Path, Media("audio/wav")]
MidiFile = Annotated[Path, Media("audio/midi")]
MarkdownFile = Annotated[Path, Media("text/markdown")]
JsonFile = Annotated[Path, Media("application/json")]
ImageFile = Annotated[Path, Media("image/png")]
CsvFile = Annotated[Path, Media("text/csv")]
TextFile = Annotated[Path, Media("text/plain")]
Url = Annotated[str, Media("text/uri-list")]


@dataclass(frozen=True)
class _LocalUri:
    kind: Literal["file", "directory"]


FileUri = Annotated[str, _LocalUri("file")]
DirectoryUri = Annotated[str, _LocalUri("directory")]


def path_from_file_uri(uri: str) -> Path:
    """Decode a local file URI, without opening a file or contacting a host."""
    parts = urlsplit(uri)
    if (
        parts.scheme != "file"
        or parts.netloc.lower() not in ("", "localhost")
        or not parts.path.startswith("/")
        or parts.path.startswith("//")
        or "?" in uri
        or "#" in uri
    ):
        raise ValueError("Expected an absolute local file:// URI with special characters encoded")
    path = Path(url2pathname(parts.path))
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("The file:// URI must name an absolute path on this machine")
    return path


def validate_local_path(path: Path, kind: Literal["file", "directory"]) -> Path:
    """Check a local path's kind and accessibility using filesystem metadata."""
    try:
        path = path.resolve(strict=True)
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ValueError(f"Path does not exist on this machine: {path}") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(f"Cannot access path on this machine: {path}") from exc
    is_dir = stat.S_ISDIR(mode)
    if (kind == "directory" and not is_dir) or (kind == "file" and not stat.S_ISREG(mode)):
        actual = "a directory" if is_dir else "a file" if stat.S_ISREG(mode) else "another kind"
        raise ValueError(f"Expected a {kind}, found {actual}: {path}")
    access = os.R_OK | os.X_OK if is_dir else os.R_OK
    if not os.access(path, access):
        raise ValueError(f"Cannot read {kind} on this machine: {path}")
    return path


SEMANTIC_MEDIA_ALIASES: Final[dict[str, str]] = {
    "PdfFile": "application/pdf",
    "AudioWav": "audio/wav",
    "MidiFile": "audio/midi",
    "MarkdownFile": "text/markdown",
    "JsonFile": "application/json",
    "ImageFile": "image/png",
    "CsvFile": "text/csv",
    "TextFile": "text/plain",
}

__all__ = [
    "SEMANTIC_MEDIA_ALIASES",
    "AudioWav",
    "CsvFile",
    "Directory",
    "DirectoryMarker",
    "DirectoryUri",
    "FileUri",
    "ImageFile",
    "JsonFile",
    "MarkdownFile",
    "Media",
    "MidiFile",
    "PdfFile",
    "Range",
    "TextFile",
    "Url",
    "path_from_file_uri",
]
