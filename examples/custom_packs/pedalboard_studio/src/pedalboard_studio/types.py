"""Named patterns and widgets for the MIDI score pack."""

from __future__ import annotations

import re
from typing import Any, TypedDict

from plynx_sdk import Widget, value_type


def validate_chord_sequence(value: ChordSequence, context: dict[str, Any]) -> None:
    """Validate the key and individual chord tokens in a progression."""
    if value["key"] not in chord_picker.context["keys"]:
        raise ValueError(f"value.key: unsupported key {value['key']!r}")
    if not value["chords"]:
        raise ValueError("value.chords: enter at least one chord")
    for index, chord in enumerate(value["chords"]):
        if not (ROMAN_CHORD.fullmatch(chord) or NAMED_CHORD.fullmatch(chord)):
            raise ValueError(f"value.chords[{index}]: unrecognized chord {chord!r}")


@value_type(
    version=1,
    validator=validate_chord_sequence,
    example={"key": "C", "chords": ["vi", "IV", "I", "V"]},
)
class ChordSequence(TypedDict):
    """Key and ordered chord tokens, one chord per bar."""

    key: str
    chords: list[str]


chord_picker = Widget(
    value=ChordSequence,
    versions=[1],
    views={
        "mini": {
            "html": "assets/chord-picker.html",
            "css": "assets/chord-picker.css",
            "js": "assets/chord-picker.js",
            "editable": True,
        },
        "full": {
            "html": "assets/chord-picker.html",
            "css": "assets/chord-picker.css",
            "js": "assets/chord-picker.js",
            "editable": True,
        },
    },
    context={
        "keys": [
            "C",
            "Cm",
            "Db",
            "D",
            "Dm",
            "Eb",
            "E",
            "Em",
            "F",
            "Fm",
            "F#",
            "G",
            "Gm",
            "Ab",
            "A",
            "Am",
            "Bb",
            "B",
            "Bm",
        ],
        "major": {
            "degrees": ["I", "ii", "iii", "IV", "V", "vi", "vii°"],
            "intervals": [0, 2, 4, 5, 7, 9, 11],
        },
        "minor": {
            "degrees": ["i", "ii°", "III", "iv", "v", "VI", "VII"],
            "intervals": [0, 2, 3, 5, 7, 8, 10],
        },
        "roman_pattern": (
            r"^([#b]?)(III|VII|II|IV|VI|I|V|iii|vii|ii|iv|vi|i|v)"
            r"(maj7|maj9|m7b5|dim7|dim|aug|sus2|sus4|add9|m7|m6|m9|7|9|6|o|°)?$"
        ),
        "named_pattern": (
            r"^([A-G])([#b]?)(maj7|maj9|m7b5|dim7|dim|aug|sus2|sus4|add9|m7|m6|m9|min|m|7|9|6|o|°)?$"
        ),
        "separator_pattern": r"[\s,|/\-]+",
    },
)

ROMAN_CHORD = re.compile(chord_picker.context["roman_pattern"])
NAMED_CHORD = re.compile(chord_picker.context["named_pattern"])
CHORD_SEPARATOR = re.compile(chord_picker.context["separator_pattern"])
MAJOR_SCALE_INTERVALS: list[int] = chord_picker.context["major"]["intervals"]
MINOR_SCALE_INTERVALS: list[int] = chord_picker.context["minor"]["intervals"]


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
            "js": "assets/pattern-grid.js",
            "editable": True,
        },
        "full": {
            "html": "assets/sequencer.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/pattern-grid.js",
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
    cells: list[bool | int]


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
        cells = row["cells"]
        if len(cells) != steps:
            raise ValueError(f"{prefix}.cells: expected {steps} cells, got {len(cells)}")
        end = 0
        for step, cell in enumerate(cells):
            path = f"{prefix}.cells[{step}]"
            if cell is False:
                continue
            if cell is not True and (type(cell) is not int or not 2 <= cell <= steps - step):
                raise ValueError(f"{path}: expected a boolean or a duration that fits in the bar")
            if step < end:
                raise ValueError(f"{path}: overlaps an earlier note on pitch {pitch}")
            end = step + int(cell)


@value_type(
    version=2,
    validator=validate_piano_roll,
    example={
        "steps": 4,
        "octaves": 2,
        "rows": [{"pitch": 36, "cells": [2, False, True, False]}],
    },
)
class PianoRollPattern(TypedDict):
    """One bar of pitched notes with a duration at each occupied start step."""

    steps: int
    octaves: int
    rows: list[PianoRollRow]


piano_roll = Widget(
    value=PianoRollPattern,
    versions=[1, 2],
    views={
        "full": {
            "html": "assets/piano-roll.html",
            "css": "assets/pattern-grid.css",
            "js": "assets/pattern-grid.js",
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
