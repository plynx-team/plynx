"""Color value declarations and view-variant widgets for the ``palette`` fixture pack."""

from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


def validate_rgb_color(value: dict[str, Any], context: dict[str, Any]) -> None:
    max_channel = context.get("max_channel", 255)
    for channel in ("r", "g", "b"):
        raw = value[channel]
        if not isinstance(raw, int) or isinstance(raw, bool) or not 0 <= raw <= 255:
            raise ValueError(f"value.{channel}: expected integer in 0..255, got {raw}")
        if isinstance(max_channel, int) and not isinstance(max_channel, bool) and raw > max_channel:
            raise ValueError(f"value.{channel}: exceeds max_channel {max_channel}")


@value_type(version=1, validator=validate_rgb_color, example={"r": 32, "g": 128, "b": 224})
class RgbColor(TypedDict):
    r: int
    g: int
    b: int


color_both = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "mini": {
            "html": "assets/mini.html",
            "css": "assets/color.css",
            "js": "assets/color.js",
            "editable": True,
        },
        "full": {
            "html": "assets/full.html",
            "css": "assets/color.css",
            "js": "assets/color.js",
            "editable": True,
        },
    },
)

color_mini_only = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "mini": {
            "html": "assets/mini.html",
            "css": "assets/color.css",
            "js": "assets/color.js",
            "editable": True,
        },
    },
)

color_mini_readonly = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "mini": {
            "html": "assets/mini.html",
            "css": "assets/color.css",
            "js": "assets/color.js",
            "editable": False,
        },
    },
)

color_full_only = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "full": {
            "html": "assets/full.html",
            "css": "assets/color.css",
            "js": "assets/color.js",
            "editable": True,
        },
    },
)

color_broken = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "mini": {
            "html": "assets/mini.html",
            "js": "assets/broken.js",
            "editable": True,
        },
    },
)


def validate_caption(value: dict[str, Any], context: dict[str, Any]) -> None:
    if len(value["text"]) > 80:
        raise ValueError("value.text: expected at most 80 characters")


@value_type(version=1, validator=validate_caption, example={"text": "Draft caption"})
class Caption(TypedDict):
    text: str


style_v1 = Widget(
    value=Caption,
    versions=[1],
    views={
        "mini": {
            "html": "assets/style_v1.html",
            "css": "assets/style_v1.css",
            "js": "assets/style_v1.js",
            "editable": True,
        },
    },
)
