"""Named patterns and grid widgets for the MIDI score pack."""

from __future__ import annotations

from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


class DrumTrack(TypedDict):
    instrument_id: str
    cells: list[bool]


def _validate_steps(steps: int) -> None:
    if not MIN_STEPS <= steps <= MAX_STEPS:
        raise ValueError(f"value.steps: expected {MIN_STEPS} to {MAX_STEPS} steps")


def _validate_cells(cells: list[bool], steps: int, prefix: str) -> None:
    if len(cells) != steps:
        raise ValueError(f"{prefix}: expected {steps} cells, got {len(cells)}")
    for step, cell in enumerate(cells):
        if not isinstance(cell, bool):
            raise ValueError(f"{prefix}[{step}]: expected a boolean")


def validate_drum_pattern(value: DrumPattern, context: dict[str, Any]) -> None:
    """Validate the grid against the pack's percussion catalog."""
    steps = value["steps"]
    _validate_steps(steps)
    seen: set[str] = set()
    for row, track in enumerate(value["tracks"]):
        prefix = f"value.tracks[{row}]"
        instrument_id = track["instrument_id"]
        if instrument_id not in INSTRUMENTS:
            raise ValueError(f"{prefix}.instrument_id: unknown instrument {instrument_id!r}")
        if instrument_id in seen:
            raise ValueError(f"{prefix}.instrument_id: duplicate instrument {instrument_id!r}")
        seen.add(instrument_id)
        _validate_cells(track["cells"], steps, f"{prefix}.cells")


@value_type(
    version=2,
    validator=validate_drum_pattern,
    example={
        "steps": 4,
        "tracks": [{"instrument_id": "kick", "cells": [True, False, True, False]}],
    },
)
class DrumPattern(TypedDict):
    """One bar of ordered percussion tracks."""

    steps: int
    tracks: list[DrumTrack]


sequencer = Widget(
    value=DrumPattern,
    versions=[2],
    views={
        "mini": {
            "html": "assets/sequencer.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/sequencer.js",
            "editable": True,
        },
        "full": {
            "html": "assets/sequencer.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/sequencer.js",
            "editable": True,
        },
    },
    context={
        "min_steps": 1,
        "max_steps": 32,
        "instruments": {
            "kick": {"label": "Kick", "drum_pitch": 36},
            "rim": {"label": "Rimshot", "drum_pitch": 37},
            "snare": {"label": "Snare", "drum_pitch": 38},
            "clap": {"label": "Clap", "drum_pitch": 39},
            "hat": {"label": "Closed hi-hat", "drum_pitch": 42},
            "tom": {"label": "Low tom", "drum_pitch": 45},
            "ohat": {"label": "Open hi-hat", "drum_pitch": 46},
            "mid_tom": {"label": "Mid tom", "drum_pitch": 47},
            "crash": {"label": "Crash", "drum_pitch": 49},
            "high_tom": {"label": "High tom", "drum_pitch": 50},
            "ride": {"label": "Ride", "drum_pitch": 51},
        },
    },
)


class PianoRollRow(TypedDict):
    pitch: int
    cells: list[bool]


def validate_piano_roll(value: PianoRollPattern, context: dict[str, Any]) -> None:
    """Validate a one-bar grid of unique MIDI pitches."""
    steps = value["steps"]
    _validate_steps(steps)
    octaves = value["octaves"]
    if not MIN_OCTAVES <= octaves <= MAX_OCTAVES:
        raise ValueError(f"value.octaves: expected {MIN_OCTAVES} to {MAX_OCTAVES} octaves")
    last_pitch = LOWEST_PITCH + 12 * octaves - 1
    seen: set[int] = set()
    for index, row in enumerate(value["rows"]):
        prefix = f"value.rows[{index}]"
        pitch = row["pitch"]
        if not LOWEST_PITCH <= pitch <= last_pitch:
            raise ValueError(f"{prefix}.pitch: expected MIDI pitch {LOWEST_PITCH} to {last_pitch}")
        if pitch in seen:
            raise ValueError(f"{prefix}.pitch: duplicate MIDI pitch {pitch}")
        seen.add(pitch)
        _validate_cells(row["cells"], steps, f"{prefix}.cells")


@value_type(
    version=1,
    validator=validate_piano_roll,
    example={
        "steps": 4,
        "octaves": 2,
        "rows": [{"pitch": 36, "cells": [True, False, True, False]}],
    },
)
class PianoRollPattern(TypedDict):
    """One bar of pitched notes with one on/off cell per step."""

    steps: int
    octaves: int
    rows: list[PianoRollRow]


piano_roll = Widget(
    value=PianoRollPattern,
    versions=[1],
    views={
        "mini": {
            "html": "assets/piano-roll.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/piano-roll.js",
            "editable": True,
        },
        "full": {
            "html": "assets/piano-roll.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/piano-roll.js",
            "editable": True,
        },
    },
    context={
        "min_steps": 1,
        "max_steps": 32,
        "lowest_pitch": 24,
        "min_octaves": 1,
        "max_octaves": 4,
    },
)

INSTRUMENTS: dict[str, dict[str, Any]] = sequencer.context["instruments"]
MIN_STEPS: int = sequencer.context["min_steps"]
MAX_STEPS: int = sequencer.context["max_steps"]
LOWEST_PITCH: int = piano_roll.context["lowest_pitch"]
MIN_OCTAVES: int = piano_roll.context["min_octaves"]
MAX_OCTAVES: int = piano_roll.context["max_octaves"]
