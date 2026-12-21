"""Operations exercising color widget views, checkpoints, wires, and HTML reports."""

from pathlib import Path
from typing import Annotated, TypedDict

from plynx_sdk import Media, Op, checkpoint_typed, op

from .types import (
    Caption,
    RgbColor,
    color_both,
    color_broken,
    color_full_only,
    color_mini_only,
    color_mini_readonly,
    style_v1,
)

HtmlReport = Annotated[Path, Media("text/html")]


def _hex(color: RgbColor) -> str:
    return f"#{color['r']:02X}{color['g']:02X}{color['b']:02X}"


class VariantShowcase(Op):
    """Consume all widget view configurations and produce typed outputs plus an HTML report."""

    TITLE = "Variant Showcase"
    CATEGORY = "Palette"

    class Outputs(TypedDict):
        both_out: Annotated[RgbColor, color_both]
        full_out: Annotated[RgbColor, color_full_only]
        hex_out: str
        report: HtmlReport

    def run(
        self,
        both: Annotated[RgbColor, color_both] = {"r": 10, "g": 20, "b": 30},  # noqa: B006
        mini_only: Annotated[RgbColor, color_mini_only] = {"r": 40, "g": 50, "b": 60},  # noqa: B006
        mini_readonly: Annotated[RgbColor, color_mini_readonly] = {"r": 70, "g": 80, "b": 90},  # noqa: B006
        full_only: Annotated[RgbColor, color_full_only] = {"r": 100, "g": 110, "b": 120},  # noqa: B006
        broken: Annotated[RgbColor, color_broken] = {"r": 130, "g": 140, "b": 150},  # noqa: B006
        plain: RgbColor = {"r": 0, "g": 0, "b": 0},  # noqa: B006
    ) -> Outputs:
        _ = (mini_only, mini_readonly, broken, plain)
        hex_code = _hex(both)
        report_path = Path("swatch_report.html")
        report_path.write_text(
            f"<!doctype html><html><body><h1 id='report-heading'>Swatch {hex_code}</h1></body></html>\n",
            encoding="utf-8",
        )
        return {
            "both_out": both,
            "full_out": full_only,
            "hex_out": hex_code,
            "report": report_path,
        }


@op(title="Review Palette Color", category="Palette")
def review_color(
    color: Annotated[RgbColor, color_both] = {"r": 32, "g": 128, "b": 180},  # noqa: B006
    max_channel: int = 200,
) -> Annotated[RgbColor, color_both]:
    """Pause for a typed color checkpoint bound to ``color_both``."""
    reviewed: RgbColor = checkpoint_typed(
        "Approve palette color",
        Annotated[RgbColor, color_both],
        context={"max_channel": max_channel},
        suggestion=color,
    )
    return reviewed


@op(title="Review Missing Widget Color", category="Palette")
def review_missing_widget(
    color: RgbColor = {"r": 15, "g": 25, "b": 35},  # noqa: B006
) -> RgbColor:
    """Pause for a typed color checkpoint referencing an uninstalled widget ID."""
    reviewed: RgbColor = checkpoint_typed(
        "Approve color without installed widget",
        RgbColor,
        widget="palette:uninstalled_widget",
        suggestion=color,
    )
    return reviewed


@op(title="Read Caption", category="Palette")
def read_caption(caption: Annotated[Caption, style_v1]) -> str:
    """Return the caption text."""
    return caption["text"]
