import os
from typing import TypedDict

from plynx_sdk import Widget, value_type

if os.environ.get("PLYNX_TEST_NO_IMPORT"):
    raise RuntimeError("Registry imported the fixture")


def validate_clip(value: dict, context: dict) -> None:
    if not 0 <= value["start_ms"] < value["end_ms"]:
        raise ValueError("value.end_ms: must follow start_ms")
    if "duration_ms" in context and value["end_ms"] > context["duration_ms"]:
        raise ValueError("value.end_ms: exceeds duration")


@value_type(version=1, validator=validate_clip, example={"start_ms": 1200, "end_ms": 3400})
class ClipRange(TypedDict):
    start_ms: int
    end_ms: int


clip_editor = Widget(
    value=ClipRange,
    versions=[1],
    views={
        "mini": {"html": "assets/mini.html", "editable": False},
        "full": {
            "html": "assets/full.html",
            "css": "assets/view.css",
            "js": "assets/view.js",
            "editable": True,
        },
    },
)


def validate_clips(value: dict, context: dict) -> None:
    for clip in value["clips"]:
        validate_clip(clip, context)


@value_type(version=1, validator=validate_clips, example={"clips": []})
class ClipList(TypedDict):
    clips: list[ClipRange]
