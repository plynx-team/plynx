# PLynx workflow examples

Run these workflows from the root of a repository checkout. Start with a built-in workflow that turns a JSON release record into a Markdown document.

```bash
uv run plynx run --input source.json_file=examples/samples/release.json examples/workflows/release_notes.yaml
```

To inspect a graph or run a demo in the browser, follow [Try PLynx with examples](../README.md#try-plynx-with-examples). To use the release notes workflow in a standalone project, see [Create your first workflow](../README.md#create-your-first-workflow).

## Built-in operations

These workflows use only `standard_io`. Run `uv run plynx ops --pack standard_io` to inspect the available operations.

| Workflow | What to try | Result |
| --- | --- | --- |
| [Release notes](workflows/release_notes.yaml) | Supply [release.json](samples/release.json) and approve the draft | Markdown release notes |
| [Stage inputs](workflows/stage_example.yaml) | Edit the message and suffix, then choose an ending | Draft and final messages |
| [Foo or woo](workflows/foo_or_woo.yaml) | Choose an answer at a checkpoint | The next operation echoes the answer |
| [Onboarding wizard](workflows/interactive_wizard_staged.yaml) | Choose a category and role together, then approve the summary | Markdown onboarding report |
| [Data bundle](workflows/data_bundle_pipeline.yaml) | Run with the [sample CSV](samples/sales_metrics.csv) or supply your own | CSV statistics, metadata, release notes and a Markdown file count |

To skip the input prompts for the stage example, pass all three fields on the command line.

```bash
uv run plynx run --non-interactive --set join.a=Hello --set 'join.b=, world' --set 'end.b=!' examples/workflows/stage_example.yaml
```

## Agent-assisted repairs

[Configure an agent CLI](../docs/guides/agentic_workflows.md) before running these samples. Both workflows ask for approval before changing the current run. Open **Technical details → Activity** to inspect the proposal and your decision.

| Workflow | What triggers the repair | Result |
| --- | --- | --- |
| [Document review](workflows/adaptive_doc_review.yaml) | The `language_tools` pack flags the French preset. Review the proposed translation step, then choose an audience and focus areas. | Markdown review brief |
| [Maintenance handoff](workflows/maintenance_handoff.yaml) | The [ticket export](samples/maintenance_handoff.json) has the approved window and owner in free text. Review the proposed extraction step. | Draft maintenance notice |

A validator can [ask for a missing value, reuse a completed artifact or redirect a featured result](../docs/guides/agentic_workflows.md#collecting-repair-inputs).

## Media workflows

Each [example pack](custom_packs/) has its own `uv.lock` and uses the SDK from this checkout.

| Workflow | What to try | Result | Requirements |
| --- | --- | --- | --- |
| [Generative art](workflows/generative_art_studio.yaml) | Change the palette, zoom and title | Mandelbrot poster | `media_studio` |
| [Video clip review](workflows/video_clip_review.yaml) | Preview the [sample video](samples/color_segments_offset.webm) and select a start and end time | JPEG frames and a timestamp manifest | `media_studio`, `ffmpeg` and `ffprobe` |
| [MIDI Groove Studio](workflows/midi_groove_studio.yaml) | Edit chords, drums, bass, tempo and bar count | Piano roll and mastered WAV | `pedalboard_studio` and `media_studio` |
| [Bach prelude](workflows/bach_prelude_c_major.yaml) | Change the source MIDI or the default tempo of 84 BPM | Piano roll and mastered piano WAV | `pedalboard_studio` and `media_studio` |
| [Podcast producer](workflows/podcast_producer_macos.yaml) | Choose a script and voice | Mixed WAV and Markdown show notes | macOS with `say`, `podcast_studio`, `pedalboard_studio` and `media_studio` |

### MIDI Groove Studio controls

The presets use 112 BPM and four bars. Use **Start Run** to run the current form values. Save from Graph to keep edits in YAML. The workflow also runs headlessly with its presets.

- **Chord progression** — Select a slot to replace a chord or use **Add chord**. In **Open in full**, change the key, remove chords or paste a progression such as `vi - IV - I - V` and select **Apply text**. The score repeats one chord per bar until it reaches **Bars**.
- **Drum pattern** — Click a square to toggle a hit. In full view, add or remove drums.
- **Bass piano roll** — Click an empty square to add a one-step note, or drag horizontally to hold a note. Click a note to remove it. Drag it to change its timing or pitch. Moving a note preserves its length and replaces overlapping notes at the destination.
- **Grid size** — In full view, change the steps per bar or set the bass range to one through four octaves starting at C1. The default is two octaves. Shrinking the grid trims held notes and removes notes outside the new range. Submitted patterns are read-only.
