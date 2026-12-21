"""RGB color formatting and interactive review operations."""

from __future__ import annotations

from typing import Annotated, TypedDict

from plynx_sdk import ImageFile, Op, Range

from standard_io.types import RgbColor, rgb_color_picker


def _format_hex(color: RgbColor) -> str:
    return f"#{color['r']:02X}{color['g']:02X}{color['b']:02X}"


class RgbToHex(Op):
    """Format an 8-bit RGB color record as an uppercase ``#RRGGBB`` hex string.

    Args:
        color: RGB color record with ``r``, ``g``, and ``b`` channels in ``0..255``.
    """

    TITLE = "Format RGB color"
    CATEGORY = "Core / Text & Data"
    CACHEABLE = True

    class Outputs(TypedDict):
        color: Annotated[RgbColor, rgb_color_picker]
        hex: str

    def run(self, color: Annotated[RgbColor, rgb_color_picker]) -> Outputs:
        return {"color": color, "hex": _format_hex(color)}


class AskRgbColor(Op):
    """Request or adjust an 8-bit RGB color through a typed checkpoint.

    Args:
        question: Prompt displayed on the checkpoint card.
        initial: Suggested RGB color shown before user edits.
        max_channel: Maximum permitted value per channel (0..255).
        reference: Optional PNG to display alongside the color in full view.
    """

    TITLE = "Ask RGB color"
    CATEGORY = "Core / Interactive"
    CACHEABLE = True

    class Outputs(TypedDict):
        color: Annotated[RgbColor, rgb_color_picker]
        hex: str

    def run(
        self,
        question: str = "Choose an RGB color:",
        initial: Annotated[RgbColor, rgb_color_picker] = {"r": 64, "g": 128, "b": 192},  # noqa: B006
        max_channel: Annotated[int, Range(0, 255, step=1)] = 255,
        reference: ImageFile | None = None,
    ) -> Outputs:
        chosen: RgbColor = self.checkpoint_typed(
            question,
            Annotated[RgbColor, rgb_color_picker],
            context={"max_channel": max_channel},
            sources=("reference",) if reference is not None else (),
            suggestion=initial,
        )
        return {"color": chosen, "hex": _format_hex(chosen)}


__all__ = [
    "AskRgbColor",
    "RgbToHex",
]
