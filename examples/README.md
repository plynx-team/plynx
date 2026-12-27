# PLynx workflow gallery

[Data bundle](#data-bundle-pipeline) · [Generative art](#generative-art-studio) · [Onboarding](#onboarding-wizard) · [Video](#video-clip-review) · [MIDI](#midi-groove-studio) · [Release notes](#release-notes) · [More workflows](#more-workflows) · [Agent repairs](#agent-assisted-repairs)

[Launch the browser UI](../README.md#try-plynx-with-examples) and choose **Graph** to inspect a workflow or **Run** to try it. The commands below run from the repository root. To inspect a CLI run in the browser, open **Runs** and select **View**.

The built-in workflows use `standard_io`. PLynx prepares an isolated environment for each [custom pack](custom_packs/) on its first run.

## Data Bundle Pipeline

[Workflow YAML](workflows/data_bundle_pipeline.yaml) · [Sample CSV](samples/sales_metrics.csv) · Built-in

Three independent steps prepare CSV statistics, metadata and release notes. Follow their connections into **Bundle Directory**, then check the file count in the Markdown audit.

```bash
uv run plynx run --non-interactive examples/workflows/data_bundle_pipeline.yaml
```

![Three branches converge on Bundle Directory. The audit reports three files.](../docs/images/data-bundle-graph.png)

## Generative Art Studio

[Workflow YAML](workflows/generative_art_studio.yaml) · Requires `media_studio`

Render a Mandelbrot image, enhance its edges and frame it as a poster. The workflow defaults to `neon_glow`. Run this command to reproduce the [README screenshot](../README.md) with a different palette, zoom and iteration limit.

```bash
uv run plynx run --non-interactive --set fractal.palette=psychedelic --set fractal.zoom=1.0 --set fractal.max_iter=22 examples/workflows/generative_art_studio.yaml
```

<img src="../docs/images/mandelbrot-poster.png" width="360" alt="Neon Labyrinth poster with a black Mandelbrot silhouette and bands of orange, pink and blue.">

To try a second version, add `--set poster.title="Solar Flare"` before the workflow path. PLynx can reuse the rendered and filtered images because only the framing step needs the title.

## Onboarding wizard

[Workflow YAML](workflows/interactive_wizard_staged.yaml) · Built-in

Choose a project category and role at one checkpoint. Select **Submit Answers** to see the summary, then **Approve & Continue** to create the Markdown report. The checkpoint collects information and the approval controls when the next stage starts.

```bash
uv run plynx run examples/workflows/interactive_wizard_staged.yaml
```

![Stepper checkpoint with Data Analytics and Data Scientist selected.](../docs/images/onboarding-checkpoint.png)

## Video clip review

[Workflow YAML](workflows/video_clip_review.yaml) · [Sample video](samples/color_segments_offset.webm) · Requires `media_studio`, `ffmpeg` and `ffprobe`

In the browser, select **Open in full** at the checkpoint. Drag the handles or enter times in milliseconds. Select **Accept**, then **Submit**. The suggested interval from 300 to 2,700 ms produces 24 JPEGs and a timestamp manifest from the sample.

```bash
uv run plynx run examples/workflows/video_clip_review.yaml
```

![Clip selector showing a red frame and the suggested 2.4-second interval.](../docs/images/video-clip-selector.png)

## MIDI Groove Studio

[Workflow YAML](workflows/midi_groove_studio.yaml) · Requires `pedalboard_studio` and `media_studio`

Edit the chords, drum pattern and bass line in the browser. Preview the combined score in **Piano roll** and listen to **Mastered WAV**. This command uses the four-bar preset at 112 BPM.

```bash
uv run plynx run --non-interactive examples/workflows/midi_groove_studio.yaml
```

![Piano roll for the four-bar preset with pitched notes above the drum hits.](../docs/images/midi-groove-score.png)

<details>
<summary>Editing chords, drums and bass</summary>

Use **Start Run** to run the current form values. Save from Graph to keep edits in YAML.

- **Chord progression** — Select a slot to replace a chord or use **Add chord**. In **Open in full**, change the key, remove chords or paste a progression such as `vi - IV - I - V` and select **Apply text**. The score repeats one chord per bar until it reaches **Bars**.
- **Drum pattern** — Click a square to toggle a hit. In full view, add or remove drums.
- **Bass piano roll** — Click an empty square to add a one-step note, or drag horizontally to hold a note. Click a note to remove it. Drag it to change its timing or pitch. Moving a note preserves its length and replaces overlapping notes at the destination.
- **Grid size** — In full view, change the steps per bar or set the bass range to one through four octaves starting at C1. The default is two octaves. Shrinking the grid trims held notes and removes notes outside the new range. Submitted patterns are read-only.

</details>

## Release notes

[Workflow YAML](workflows/release_notes.yaml) · [Sample JSON](samples/release.json) · Built-in

Extract the release details from JSON and approve the draft before generating Markdown. The [standalone quickstart](../README.md#create-your-first-workflow) shows how to switch from the CLI to the browser at the approval step.

```bash
uv run plynx run --input source.json_file=examples/samples/release.json examples/workflows/release_notes.yaml
```

![Graph showing the draft ready for review while the Markdown report waits for approval.](../docs/images/release-notes-graph.png)

## More workflows

| Workflow | What to try | Requirements |
| --- | --- | --- |
| [Stage inputs](workflows/stage_example.yaml) | Edit a message and suffix, then choose an ending in the next stage. | Built-in |
| [Foo or woo](workflows/foo_or_woo.yaml) | Choose an answer at a checkpoint and watch the next operation echo it. | Built-in |
| [Bach prelude](workflows/bach_prelude_c_major.yaml) | Change the source MIDI or the default tempo of 84 BPM and compare the piano roll and mastered WAV. | `pedalboard_studio` and `media_studio` |
| [Podcast producer](workflows/podcast_producer_macos.yaml) | Choose a script and voice to produce a mixed WAV and Markdown show notes. | macOS with `say`, `podcast_studio`, `pedalboard_studio` and `media_studio` |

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
