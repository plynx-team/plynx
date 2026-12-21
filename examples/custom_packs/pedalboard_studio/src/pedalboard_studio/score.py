"""Universal MIDI score generators and combinators for ``pedalboard_studio``.

Every op in this module outputs a canonical ``MidiFile`` (``audio/midi``) that wires
directly into any synthesizer (``AcousticPianoSynth``, ``PolySynth``, ``DrumSynth``)
or visualizer (``MidiPianoRoll``).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from plynx_sdk import JsonFile, MidiFile, Op, Range

from pedalboard_studio.midi_io import (
    DRUM_CHANNEL,
    MidiNote,
    MidiScore,
    read_midi,
    write_midi,
)
from pedalboard_studio.types import (
    CHORD_SEPARATOR,
    INSTRUMENTS,
    MAJOR_SCALE_INTERVALS,
    MINOR_SCALE_INTERVALS,
    NAMED_CHORD,
    ROMAN_CHORD,
    ChordSequence,
    DrumPattern,
    PianoRollPattern,
    chord_picker,
    piano_roll,
    sequencer,
    validate_chord_sequence,
    validate_drum_pattern,
    validate_piano_roll,
)

# ---------------------------------------------------------------------------
# Music theory tables for Roman numeral & chord-symbol parsing
# ---------------------------------------------------------------------------

_KEY_ROOT_SEMITONES: dict[str, int] = {
    "C": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
}

_ROMAN_TO_DEGREE: dict[str, int] = {
    "I": 0,
    "II": 1,
    "III": 2,
    "IV": 3,
    "V": 4,
    "VI": 5,
    "VII": 6,
}

_QUALITY_INTERVALS: dict[str, tuple[int, ...]] = {
    "maj": (0, 4, 7),
    "min": (0, 3, 7),
    "m": (0, 3, 7),
    "dim": (0, 3, 6),
    "o": (0, 3, 6),
    "°": (0, 3, 6),
    "aug": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "dim7": (0, 3, 6, 9),
    "m7b5": (0, 3, 6, 10),
    "add9": (0, 4, 7, 14),
    "9": (0, 4, 7, 10, 14),
    "maj9": (0, 4, 7, 11, 14),
    "m9": (0, 3, 7, 10, 14),
}

KEY_CHOICES = Literal[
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
]


def _parse_key(key: str) -> tuple[int, bool]:
    """Return ``(root_semitone, is_minor)`` for a key string like ``'C'`` or ``'Dm'``."""
    cleaned = key.strip()
    is_minor = cleaned.endswith("m") and len(cleaned) >= 2
    root_name = cleaned[:-1] if is_minor else cleaned
    root_semitone = _KEY_ROOT_SEMITONES.get(root_name, 0)
    return root_semitone, is_minor


def _parse_chord_token(
    token: str, key_root: int, is_minor_key: bool, base_octave: int
) -> list[int]:
    """Resolve a Roman numeral (``vi``, ``ii7``) or chord name (``Dm7``) to MIDI pitches."""
    raw = token.strip()
    if "/" in raw:
        raw = raw.split("/", 1)[0].strip()

    base_midi = (base_octave + 1) * 12

    roman_match = ROMAN_CHORD.fullmatch(raw)
    if roman_match:
        accidental, numeral, quality = roman_match.groups()
        degree = _ROMAN_TO_DEGREE[numeral.upper()]
        scale = MINOR_SCALE_INTERVALS if is_minor_key else MAJOR_SCALE_INTERVALS
        semitone = key_root + scale[degree]
        if accidental == "#":
            semitone += 1
        elif accidental == "b":
            semitone -= 1
        is_lower = numeral.islower()
        if not quality:
            quality_key = "min" if is_lower else "maj"
        elif quality == "7" and is_lower:
            quality_key = "m7"
        else:
            quality_key = quality
        intervals = _QUALITY_INTERVALS.get(quality_key, (0, 4, 7))
        root_midi = base_midi + (semitone % 12)
        return [max(24, min(108, root_midi + iv)) for iv in intervals]

    chord_match = NAMED_CHORD.fullmatch(raw)
    if chord_match:
        letter, accidental, quality = chord_match.groups()
        root_name = f"{letter}{accidental}"
        semitone = _KEY_ROOT_SEMITONES.get(root_name, 0)
        quality_key = quality or "maj"
        intervals = _QUALITY_INTERVALS.get(quality_key, (0, 4, 7))
        root_midi = base_midi + semitone
        return [max(24, min(108, root_midi + iv)) for iv in intervals]

    raise ValueError(f"Unrecognized chord or Roman numeral token: {token!r}")


def _parse_progression_tokens(progression: str) -> list[str]:
    """Split a chord progression string like ``'vi - IV - I - V'`` into tokens."""
    tokens = [tok for tok in CHORD_SEPARATOR.split(progression.strip()) if tok]
    if not tokens:
        raise ValueError("Chord progression cannot be empty.")
    return tokens


class ChordProgressionScore(Op):
    """Generate a Standard MIDI File from a Roman numeral or chord-symbol progression.

    Supports both Roman numeral notation (relative to ``key``) and explicit chord symbols,
    rendering smooth bass + voicing patterns ready for ``AcousticPianoSynth`` or ``PolySynth``.

    ### Progression Syntax
    Separate chords with `-`, spaces, `|`, or commas:
    - **Pop Classic:** `I - V - vi - IV`
    - **Emotional / Cinematic:** `vi - IV - I - V`
    - **Jazz ii-V-I:** `ii7 - V7 - Imaj7 - VI7`
    - **Lo-Fi Chill:** `ii9 - V7 - Imaj7 - vi7`
    - **Explicit Chords:** `Am7 - Fmaj7 - Cmaj7 - G7`

    ### Supported Qualities
    Uppercase numerals (`I`, `IV`, `V`) are major; lowercase (`ii`, `iii`, `vi`) are minor.
    Qualities: `maj7`, `m7`, `7`, `dim`, `dim7`, `m7b5`, `aug`, `sus2`, `sus4`,
    `6`, `m6`, `add9`, `9`, `maj9`, `m9`.
    """

    TITLE = "Chord Progression Score"
    CATEGORY = "Audio / Score"
    CACHEABLE = True

    class Outputs(TypedDict):
        midi: MidiFile
        bpm: int
        bars: int
        note_count: int
        duration_sec: float

    def run(
        self,
        progression: str = "vi - IV - I - V",
        key: KEY_CHOICES = "C",
        bpm: Annotated[int, Range(40, 220)] = 92,
        bars: Annotated[int, Range(1, 32)] = 8,
        voicing_style: Literal["block", "arpeggio", "waltz", "strumming"] = "arpeggio",
        octave: Annotated[int, Range(2, 6)] = 4,
        *,
        chord_sequence: Annotated[ChordSequence, chord_picker] | None = None,
    ) -> Outputs:
        """Render a chord progression into a Standard MIDI File.

        Args:
            progression: Roman numeral or chord symbol progression (e.g. 'vi - IV - I - V').
            key: Musical key signature (major or minor, e.g. 'C', 'Am', 'F#', 'Bb').
            bpm: Tempo in beats per minute.
            bars: Total number of bars to generate (loops through the progression).
            voicing_style: How each chord is played ('block', 'arpeggio', 'waltz', 'strumming').
            octave: Base octave for chord voicings (bass plays one octave below).
            chord_sequence: Key and ordered chords. When provided, overrides progression and key.

        Returns:
            MIDI file, tempo in BPM, bar count, note count, and duration in seconds.
        """
        score_key: str = key
        if chord_sequence is None:
            tokens = _parse_progression_tokens(progression)
        else:
            validate_chord_sequence(chord_sequence, {})
            tokens = chord_sequence["chords"]
            score_key = chord_sequence["key"]
            progression = " - ".join(tokens)
        print(
            f"Parsing chord progression '{progression}' in key {score_key} ({len(tokens)} chords)...",
            flush=True,
        )
        key_root, is_minor_key = _parse_key(score_key)
        chords = [_parse_chord_token(tok, key_root, is_minor_key, octave) for tok in tokens]

        beat_sec = 60.0 / float(bpm)
        beats_per_bar = 3 if voicing_style == "waltz" else 4
        bar_sec = beat_sec * beats_per_bar
        notes: list[MidiNote] = []

        for bar_idx in range(bars):
            chord = chords[bar_idx % len(chords)]
            bar_start = bar_idx * bar_sec
            bass_pitch = max(24, chord[0] - 12)

            if voicing_style == "block":
                # Sustained bass + full chord pad across the bar
                notes.append(
                    MidiNote(
                        pitch=bass_pitch,
                        start_sec=bar_start,
                        duration_sec=bar_sec * 0.95,
                        velocity=92,
                        channel=0,
                    )
                )
                for idx, pitch in enumerate(chord):
                    vel = 84 if idx == 0 else 76
                    notes.append(
                        MidiNote(
                            pitch=pitch,
                            start_sec=bar_start,
                            duration_sec=bar_sec * 0.92,
                            velocity=vel,
                            channel=0,
                        )
                    )

            elif voicing_style == "arpeggio":
                # Held bass + eighth-note rolling arpeggio up and down
                notes.append(
                    MidiNote(
                        pitch=bass_pitch,
                        start_sec=bar_start,
                        duration_sec=bar_sec * 0.92,
                        velocity=90,
                        channel=0,
                    )
                )
                arp_pool = list(chord) + ([chord[0] + 12] if chord[0] + 12 <= 108 else [])
                eighth = beat_sec / 2.0
                for step in range(8):
                    idx = step % len(arp_pool)
                    pitch = arp_pool[idx]
                    vel = 88 if step % 4 == 0 else 72
                    notes.append(
                        MidiNote(
                            pitch=pitch,
                            start_sec=bar_start + step * eighth,
                            duration_sec=eighth * 1.6,
                            velocity=vel,
                            channel=0,
                        )
                    )

            elif voicing_style == "waltz":
                # 3/4 time: bass on beat 1, chord hits on beats 2 and 3
                notes.append(
                    MidiNote(
                        pitch=bass_pitch,
                        start_sec=bar_start,
                        duration_sec=beat_sec * 1.5,
                        velocity=96,
                        channel=0,
                    )
                )
                for beat in (1, 2):
                    for pitch in chord:
                        notes.append(
                            MidiNote(
                                pitch=pitch,
                                start_sec=bar_start + beat * beat_sec,
                                duration_sec=beat_sec * 0.75,
                                velocity=74 if beat == 1 else 68,
                                channel=0,
                            )
                        )

            else:
                # strumming: acoustic rhythm pattern with slight roll across strings
                strum_beats = [0.0, 1.5, 2.0, 3.0, 3.5]
                notes.append(
                    MidiNote(
                        pitch=bass_pitch,
                        start_sec=bar_start,
                        duration_sec=beat_sec * 2.0,
                        velocity=92,
                        channel=0,
                    )
                )
                notes.append(
                    MidiNote(
                        pitch=bass_pitch,
                        start_sec=bar_start + 2.0 * beat_sec,
                        duration_sec=beat_sec * 1.8,
                        velocity=86,
                        channel=0,
                    )
                )
                for s_idx, b_offset in enumerate(strum_beats):
                    base_t = bar_start + b_offset * beat_sec
                    dur = beat_sec * (1.2 if s_idx in (0, 2) else 0.55)
                    for n_idx, pitch in enumerate(chord):
                        roll = n_idx * 0.014
                        vel = 86 if s_idx in (0, 2) else 70
                        notes.append(
                            MidiNote(
                                pitch=pitch,
                                start_sec=base_t + roll,
                                duration_sec=dur,
                                velocity=vel,
                                channel=0,
                            )
                        )

        score = MidiScore(
            notes=notes,
            tempo_bpm=float(bpm),
            title=f"Chord Progression ({score_key}): {progression}",
        )
        out_path = Path("chord_progression.mid")
        write_midi(out_path, score)
        self.set_run_title(f"{score_key} ({progression}) · {bpm} BPM · {bars} bars")
        print(
            f"Wrote {out_path.name} ({bars} bars, {voicing_style}, {bpm} BPM, "
            f"{len(notes)} notes, {bar_sec * bars:.2f}s)",
            flush=True,
        )
        return {
            "midi": out_path,
            "bpm": bpm,
            "bars": bars,
            "note_count": len(notes),
            "duration_sec": round(bar_sec * bars, 3),
        }


class StepSequencer(Op):
    """Render repeating General MIDI percussion hits and pitched notes."""

    TITLE = "Step Sequencer"
    CATEGORY = "Audio / Score"
    CACHEABLE = True

    class Outputs(TypedDict):
        midi: MidiFile
        note_count: int
        duration_sec: float

    def run(
        self,
        pattern: Annotated[DrumPattern, sequencer] = {  # noqa: B006 - literal port default
            "steps": 16,
            "tracks": [
                {
                    "instrument_id": "kick",
                    "cells": [
                        True,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                    ],
                },
                {
                    "instrument_id": "snare",
                    "cells": [
                        False,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                        False,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                    ],
                },
                {
                    "instrument_id": "hat",
                    "cells": [
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                        True,
                        False,
                    ],
                },
                {
                    "instrument_id": "clap",
                    "cells": [
                        False,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                        False,
                        False,
                        False,
                        False,
                        True,
                        False,
                        False,
                        False,
                    ],
                },
            ],
        },
        bpm: Annotated[int, Range(40, 220)] = 110,
        bars: Annotated[int, Range(1, 32)] = 4,
        swing: Annotated[float, Range(0.0, 0.5)] = 0.0,
        *,
        bass_pattern: Annotated[PianoRollPattern, piano_roll] = {  # noqa: B006
            "steps": 16,
            "octaves": 2,
            "rows": [],
        },
    ) -> Outputs:
        """Repeat the percussion and piano roll grids in a multi-channel MIDI file.

        Args:
            pattern: Ordered percussion tracks with one on/off cell per step.
            bpm: Tempo in beats per minute.
            bars: Number of bars to repeat the pattern.
            swing: Fraction of one step by which to delay odd-indexed steps.
            bass_pattern: MIDI pitch rows with note start and duration encoded by step.
        """
        validate_drum_pattern(pattern, {})
        validate_piano_roll(bass_pattern, {})
        hits = [
            (INSTRUMENTS[track["instrument_id"]]["drum_pitch"], step, 1)
            for track in pattern["tracks"]
            for step, active in enumerate(track["cells"])
            if active
        ]
        bass_notes = [
            (row["pitch"], step, int(cell))
            for row in bass_pattern["rows"]
            for step, cell in enumerate(row["cells"])
            if cell
        ]
        bar_sec = (60.0 / bpm) * 4
        notes: list[MidiNote] = []
        for steps, events, channel, velocity in (
            (pattern["steps"], hits, DRUM_CHANNEL, 96),
            (bass_pattern["steps"], bass_notes, 0, 92),
        ):
            step_sec = bar_sec / steps
            for pitch, step, length in events:
                swing_offset = step_sec * swing if step % 2 == 1 else 0.0
                remaining = length * step_sec - swing_offset
                duration = (
                    min(step_sec * 0.85, remaining)
                    if channel == DRUM_CHANNEL
                    else remaining - min(step_sec, remaining) * 0.08
                )
                for bar in range(bars):
                    notes.append(
                        MidiNote(
                            pitch=pitch,
                            start_sec=(bar * steps + step) * step_sec + swing_offset,
                            duration_sec=duration,
                            velocity=velocity,
                            channel=channel,
                        )
                    )

        total_duration = round(bars * bar_sec, 3)
        score = MidiScore(notes=notes, tempo_bpm=float(bpm), title="Step Sequencer Pattern")
        out_path = Path("sequencer_pattern.mid")
        write_midi(out_path, score)
        print(
            f"Wrote {out_path.name} ({len(notes)} notes, {total_duration:.2f}s)",
            flush=True,
        )
        return {
            "midi": out_path,
            "note_count": len(notes),
            "duration_sec": total_duration,
        }


class MidiMerge(Op):
    """Merge two or more MIDI files into a single multi-channel Standard MIDI File.

    Preserves **Channel 9** (General MIDI drums/percussion) across all inputs and assigns
    melodic tracks to separate non-colliding MIDI channels so downstream synthesizers and
    ``MidiPianoRoll`` keep voices cleanly separated.

    Supports dynamic extra inputs (`+ Add input` in the Inspector) to merge 3, 4, or more tracks.
    """

    TITLE = "MIDI Track Merger"
    CATEGORY = "Audio / Score"
    CACHEABLE = True
    ALLOW_EXTRA_INPUTS = True

    class Outputs(TypedDict):
        midi: MidiFile
        track_count: int
        note_count: int

    def run(
        self,
        track_a: MidiFile,
        track_b: MidiFile | None = None,
        **extra_tracks: MidiFile,
    ) -> Outputs:
        """Merge multiple MIDI files onto distinct channels.

        Args:
            track_a: Primary MIDI file (determines master tempo).
            track_b: Optional second MIDI file to layer onto the score.
            **extra_tracks: Arbitrary additional MIDI tracks to merge.

        Returns:
            Dictionary containing merged `midi`, `track_count`, and `note_count`.
        """
        input_paths: list[Path] = [Path(track_a)]
        if track_b is not None:
            input_paths.append(Path(track_b))
        for key in sorted(extra_tracks):
            val = extra_tracks[key]
            if val is not None:
                input_paths.append(Path(val))

        print(f"Reading {len(input_paths)} MIDI file(s) to merge...", flush=True)
        scores = [read_midi(p) for p in input_paths]
        master_bpm = scores[0].tempo_bpm if scores else 120.0

        used_melodic_channels: set[int] = set()
        merged_notes: list[MidiNote] = []

        for score in scores:
            channel_remap: dict[int, int] = {}
            for note in score.notes:
                if note.channel == DRUM_CHANNEL:
                    target_ch = DRUM_CHANNEL
                else:
                    if note.channel not in channel_remap:
                        candidate = note.channel
                        if candidate in used_melodic_channels or candidate == DRUM_CHANNEL:
                            # Find first unused melodic channel
                            candidate = next(
                                (
                                    c
                                    for c in range(16)
                                    if c != DRUM_CHANNEL and c not in used_melodic_channels
                                ),
                                note.channel,
                            )
                        channel_remap[note.channel] = candidate
                        used_melodic_channels.add(candidate)
                    target_ch = channel_remap[note.channel]

                merged_notes.append(
                    MidiNote(
                        pitch=note.pitch,
                        start_sec=note.start_sec,
                        duration_sec=note.duration_sec,
                        velocity=note.velocity,
                        channel=target_ch,
                    )
                )

        merged_notes.sort(key=lambda n: (n.start_sec, n.channel, n.pitch))
        merged = MidiScore(
            notes=merged_notes,
            tempo_bpm=master_bpm,
            title=f"Merged MIDI ({len(scores)} tracks)",
        )
        out_path = Path("merged.mid")
        write_midi(out_path, merged)
        print(
            f"Merged {len(scores)} track(s) ({len(merged_notes)} notes, {master_bpm:.0f} BPM) "
            f"-> {out_path.name}",
            flush=True,
        )
        return {
            "midi": out_path,
            "track_count": len(scores),
            "note_count": len(merged_notes),
        }


class MidiTransform(Op):
    """Adjust tempo, pitch transposition, velocity dynamics, or bar length of any MIDI file.

    Accepts any Standard MIDI File (``.mid``) and outputs a transformed ``MidiFile`` plus a
    JSON summary of note count, tempo, and duration. Melodic channels are transposed cleanly
    while General MIDI percussion (Channel 9) pitches remain untouched.
    """

    TITLE = "MIDI Transform & Trim"
    CATEGORY = "Audio / Score"
    CACHEABLE = True

    class Outputs(TypedDict):
        midi: MidiFile
        metadata: JsonFile
        note_count: int
        duration_sec: float

    def run(
        self,
        midi: MidiFile,
        tempo_bpm: Annotated[int, Range(0, 240)] = 0,
        transpose_semitones: Annotated[int, Range(-24, 24)] = 0,
        dynamics: Literal["original", "expressive", "flat", "crescendo"] = "original",
        max_bars: Annotated[int, Range(0, 128)] = 0,
    ) -> Outputs:
        """Transform tempo, transposition, dynamics, or bar length of an input MIDI file.

        Args:
            midi: Input Standard MIDI File to transform.
            tempo_bpm: Target tempo in BPM (0 keeps the input MIDI file's original tempo).
            transpose_semitones: Semitone shift applied to non-percussion channels (-24 to +24).
            dynamics: Velocity phrasing curve ('original', 'expressive', 'flat', or 'crescendo').
            max_bars: Trim output to the first N 4/4 bars (0 keeps the entire score).

        Returns:
            Dictionary containing `midi`, `metadata`, `note_count`, and `duration_sec`.
        """
        print(f"Parsing MIDI file: {Path(midi).name}", flush=True)
        src_score = read_midi(Path(midi))
        orig_bpm = max(20.0, float(src_score.tempo_bpm))
        target_bpm = float(tempo_bpm) if tempo_bpm > 0 else orig_bpm
        print(
            f"Transforming score ({orig_bpm:.0f} -> {target_bpm:.0f} BPM, "
            f"transpose={transpose_semitones:+d}, dynamics={dynamics})...",
            flush=True,
        )
        time_scale = orig_bpm / target_bpm

        bar_duration_sec = (60.0 / target_bpm) * 4.0
        cutoff_sec = (max_bars * bar_duration_sec) if max_bars > 0 else None

        scaled_notes: list[MidiNote] = []
        for note in src_score.notes:
            new_start = note.start_sec * time_scale
            if cutoff_sec is not None and new_start >= cutoff_sec - 1e-6:
                continue
            new_dur = note.duration_sec * time_scale
            if cutoff_sec is not None and new_start + new_dur > cutoff_sec:
                new_dur = max(0.02, cutoff_sec - new_start)

            new_pitch = (
                note.pitch
                if note.channel == DRUM_CHANNEL
                else max(0, min(127, note.pitch + transpose_semitones))
            )
            scaled_notes.append(
                MidiNote(
                    pitch=new_pitch,
                    start_sec=new_start,
                    duration_sec=new_dur,
                    velocity=note.velocity,
                    channel=note.channel,
                )
            )

        total_span = max(
            (n.start_sec + n.duration_sec for n in scaled_notes),
            default=0.0,
        )
        if dynamics != "original" and scaled_notes:
            shaped_notes: list[MidiNote] = []
            denom = max(total_span, 1e-6)
            for n in scaled_notes:
                progress = min(1.0, max(0.0, n.start_sec / denom))
                if dynamics == "expressive":
                    curve = 0.72 + 0.28 * math.sin(progress * math.pi)
                    vel = round(min(127.0, max(1.0, n.velocity * curve / 0.85)))
                elif dynamics == "crescendo":
                    vel = round(56.0 + 64.0 * progress)
                else:  # flat
                    vel = 96
                shaped_notes.append(
                    MidiNote(
                        pitch=n.pitch,
                        start_sec=n.start_sec,
                        duration_sec=n.duration_sec,
                        velocity=max(1, min(127, int(vel))),
                        channel=n.channel,
                    )
                )
            scaled_notes = shaped_notes

        out_score = MidiScore(
            notes=scaled_notes,
            tempo_bpm=target_bpm,
            title=src_score.title or Path(midi).stem,
        )
        out_midi = Path("transformed.mid")
        write_midi(out_midi, out_score)

        bars_estimated = round(total_span / bar_duration_sec, 2) if bar_duration_sec > 0 else 0.0
        meta: dict[str, Any] = {
            "title": out_score.title,
            "source_tempo_bpm": round(orig_bpm, 2),
            "tempo_bpm": round(target_bpm, 2),
            "transpose_semitones": transpose_semitones,
            "dynamics": dynamics,
            "bars_estimated": bars_estimated,
            "total_duration_sec": round(total_span, 3),
            "notes_count": len(scaled_notes),
        }
        meta_path = Path("score_metadata.json")
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        title_parts = [out_score.title, f"{target_bpm:.0f} BPM"]
        if max_bars > 0:
            title_parts.append(f"{max_bars} bars")
        if transpose_semitones != 0:
            title_parts.append(f"{transpose_semitones:+d} st")
        self.set_run_title(" · ".join(title_parts))
        print(
            f"Wrote {out_midi.name} and {meta_path.name} "
            f"({len(scaled_notes)} notes, {total_span:.2f}s)",
            flush=True,
        )

        return {
            "midi": out_midi,
            "metadata": meta_path,
            "note_count": len(scaled_notes),
            "duration_sec": round(total_span, 3),
        }


__all__ = [
    "KEY_CHOICES",
    "ChordProgressionScore",
    "MidiMerge",
    "MidiTransform",
    "StepSequencer",
]
