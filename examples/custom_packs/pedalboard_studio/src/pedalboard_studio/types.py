"""Named pattern value and sequencer widget for the MIDI score pack."""

from __future__ import annotations

from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


class DrumTrack(TypedDict):
    instrument_id: str
    cells: list[str]


def validate_drum_pattern(value: DrumPattern, context: dict[str, Any]) -> None:
    """Validate the grid against the pack's instrument catalog and cell choices."""
    steps = value["steps"]
    if not MIN_STEPS <= steps <= MAX_STEPS:
        raise ValueError(f"value.steps: expected {MIN_STEPS} to {MAX_STEPS} steps")
    seen: set[str] = set()
    for row, track in enumerate(value["tracks"]):
        prefix = f"value.tracks[{row}]"
        instrument_id = track["instrument_id"]
        if instrument_id not in INSTRUMENTS:
            raise ValueError(f"{prefix}.instrument_id: unknown instrument {instrument_id!r}")
        if instrument_id in seen:
            raise ValueError(f"{prefix}.instrument_id: duplicate instrument {instrument_id!r}")
        seen.add(instrument_id)
        cells = track["cells"]
        if len(cells) != steps:
            raise ValueError(f"{prefix}.cells: expected {steps} cells, got {len(cells)}")
        choices = DRUM_VELOCITIES if "drum_pitch" in INSTRUMENTS[instrument_id] else BASS_PITCHES
        for step, cell in enumerate(cells):
            if cell not in choices:
                raise ValueError(
                    f"{prefix}.cells[{step}]: invalid cell {cell!r} for {instrument_id}"
                )
            if cell == "hold" and (step == 0 or cells[step - 1] == "rest"):
                raise ValueError(f"{prefix}.cells[{step}]: hold must follow a note or another hold")


@value_type(
    version=1,
    validator=validate_drum_pattern,
    example={
        "steps": 4,
        "tracks": [{"instrument_id": "kick", "cells": ["hit", "rest", "ghost", "rest"]}],
    },
)
class DrumPattern(TypedDict):
    """One bar of ordered percussion and bass tracks."""

    steps: int
    tracks: list[DrumTrack]


sequencer = Widget(
    value=DrumPattern,
    versions=[1],
    views={
        "mini": {
            "html": "assets/sequencer.html",
            "css": "assets/sequencer.css",
            "js": "assets/sequencer.js",
            "editable": True,
        },
        "full": {
            "html": "assets/sequencer.html",
            "css": "assets/sequencer.css",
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
            "bass": {"label": "Bass"},
        },
        "drum_velocities": {"rest": 0, "hit": 96, "accent": 120, "ghost": 56},
        "bass_pitches": {
            "rest": 0,
            "hold": 0,
            "C1": 24,
            "C#1": 25,
            "D1": 26,
            "D#1": 27,
            "E1": 28,
            "F1": 29,
            "F#1": 30,
            "G1": 31,
            "G#1": 32,
            "A1": 33,
            "A#1": 34,
            "B1": 35,
            "C2": 36,
            "C#2": 37,
            "D2": 38,
            "D#2": 39,
            "E2": 40,
            "F2": 41,
            "F#2": 42,
            "G2": 43,
            "G#2": 44,
            "A2": 45,
            "A#2": 46,
            "B2": 47,
        },
        "toggle": {"drum": "hit", "bass": "C2"},
    },
)

# This mapping is imported by StepSequencer, so pitch or velocity changes invalidate its cache.
INSTRUMENTS: dict[str, dict[str, Any]] = sequencer.context["instruments"]
DRUM_VELOCITIES: dict[str, int] = sequencer.context["drum_velocities"]
BASS_PITCHES: dict[str, int] = sequencer.context["bass_pitches"]
MIN_STEPS: int = sequencer.context["min_steps"]
MAX_STEPS: int = sequencer.context["max_steps"]
