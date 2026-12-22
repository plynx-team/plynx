"""Named JSON records and clip selector widget metadata for ``media_studio``."""

from __future__ import annotations

from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


def validate_clip_range(value: dict[str, Any], context: dict[str, Any]) -> None:
    """Validate an end-exclusive millisecond interval ``[start_ms, end_ms)``."""
    start_ms = value["start_ms"]
    end_ms = value["end_ms"]
    if start_ms < 0:
        raise ValueError("value.start_ms: must be >= 0")
    if end_ms <= start_ms:
        raise ValueError("value.end_ms: must follow start_ms")
    duration_ms = context.get("duration_ms")
    if isinstance(duration_ms, int) and not isinstance(duration_ms, bool):
        if duration_ms <= 0:
            raise ValueError("value.end_ms: source duration_ms must be positive")
        if end_ms > duration_ms:
            raise ValueError(f"value.end_ms: exceeds duration ({duration_ms} ms)")


@value_type(version=1, validator=validate_clip_range, example={"start_ms": 0, "end_ms": 1000})
class ClipRange(TypedDict):
    """End-exclusive integer millisecond interval from the first displayed source frame."""

    start_ms: int
    end_ms: int


class ClipProposal(TypedDict):
    """A labeled candidate clip interval bounded by the source duration."""

    label: str
    clip: ClipRange


def validate_video_clip_proposals(value: dict[str, Any], context: dict[str, Any]) -> None:
    """Validate source-bound duration, offset, default interval, and proposed clips."""
    del context
    sha = value["source_sha256"]
    if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
        raise ValueError("value.source_sha256: expected lowercase 64-character hex SHA-256")
    duration_ms = value["duration_ms"]
    if duration_ms <= 0:
        raise ValueError("value.duration_ms: must be positive")
    clip_ctx = {"duration_ms": duration_ms}
    try:
        validate_clip_range(value["default_clip"], clip_ctx)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("value."):
            raise ValueError(f"value.default_clip.{msg.removeprefix('value.')}") from exc
        raise
    for idx, item in enumerate(value["proposals"]):
        if not item["label"].strip():
            raise ValueError(f"value.proposals[{idx}].label: must be non-empty")
        try:
            validate_clip_range(item["clip"], clip_ctx)
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("value."):
                raise ValueError(
                    f"value.proposals[{idx}].clip.{msg.removeprefix('value.')}"
                ) from exc
            raise


@value_type(
    version=1,
    validator=validate_video_clip_proposals,
    example={
        "source_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
        "duration_ms": 3000,
        "source_offset_ms": 0,
        "default_clip": {"start_ms": 300, "end_ms": 2700},
        "proposals": [
            {"label": "Trimmed range", "clip": {"start_ms": 300, "end_ms": 2700}},
            {"label": "Full video", "clip": {"start_ms": 0, "end_ms": 3000}},
        ],
    },
)
class VideoClipProposals(TypedDict):
    """Duration, stream offset, and proposed intervals bound to one recorded source video."""

    source_sha256: str
    duration_ms: int
    source_offset_ms: int
    default_clip: ClipRange
    proposals: list[ClipProposal]


clip_selector = Widget(
    value=ClipRange,
    versions=[1],
    views={
        "mini": {
            "html": "assets/clip_mini.html",
            "css": "assets/clip_selector.css",
            "js": "assets/clip_selector.js",
            "editable": False,
        },
        "full": {
            "html": "assets/clip_full.html",
            "css": "assets/clip_selector.css",
            "js": "assets/clip_selector.js",
            "editable": True,
            "confirm_edits": True,
        },
    },
)
