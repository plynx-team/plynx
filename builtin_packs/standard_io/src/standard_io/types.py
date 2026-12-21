"""Core value types and widget declarations for ``standard_io``."""

from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


def validate_rgb_color(value: dict[str, Any], context: dict[str, Any]) -> None:
    """Validate 8-bit RGB channels and optional ``max_channel`` context limit."""
    max_channel = context.get("max_channel", 255)
    for channel in ("r", "g", "b"):
        raw = value[channel]
        if not isinstance(raw, int) or isinstance(raw, bool) or not 0 <= raw <= 255:
            raise ValueError(f"value.{channel}: expected integer in 0..255, got {raw}")
        if isinstance(max_channel, int) and not isinstance(max_channel, bool) and raw > max_channel:
            raise ValueError(f"value.{channel}: exceeds max_channel {max_channel}")


@value_type(version=1, validator=validate_rgb_color, example={"r": 64, "g": 128, "b": 192})
class RgbColor(TypedDict):
    r: int
    g: int
    b: int


rgb_color_picker = Widget(
    value=RgbColor,
    versions=[1],
    views={
        "mini": {
            "html": "assets/rgb_color_mini.html",
            "css": "assets/rgb_color.css",
            "js": "assets/rgb_color.js",
            "editable": True,
        },
        "full": {
            "html": "assets/rgb_color_full.html",
            "css": "assets/rgb_color.css",
            "js": "assets/rgb_color.js",
            "editable": True,
        },
    },
)
