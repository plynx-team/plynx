# PLynx

**PLynx** is a local-first workflow engine for building and running reproducible DAGs. Workflows are plain YAML; operations are plain Python (`Op` or `@op`) running in isolated `uv` environments. Outputs are content-addressed and cached locally in `.plynx/`.

From the browser, launch a workflow, answer checkpoints in **Stepper**, and inspect the run in **Graph**.

![The PLynx Stepper paused at a video checkpoint, with a source preview and trim handles](docs/images/plynx-clip-review.webp)

*A Structure from Motion workflow pauses for clip selection before reconstructing the scene.*

## Highlights

- **Local-First**: Runs against local files, SQLite (WAL), and a content-addressed blob store in `.plynx/`. No database server or daemon required.
- **Isolated Environments**: Custom Node Packs run in isolated `uv` virtual environments with pinned `uv.lock` dependencies. Built-in `standard_io` ops run with stdlib only.
- **Content-Addressed Caching**: Cache keys hash the op entrypoint, op source file bytes, pack `uv.lock`, input file/directory hashes, scalar parameters, and checkpoint answers, with automatic early cutoff.
- **Stage inputs**: The browser and interactive CLI review editable inputs before each stage. Unattended runs use the supplied value, then the authored preset, then the Python default. [Stage declarations and input review](docs/guides/create_workflow.md)
- **Human-in-the-Loop**: `checkpoint()` prompts and stage approval gates (`require_approval: true`) pause runs for terminal or web UI input. Each run retains its questions, answers and stage decisions in arrival order. Retrying the same submission returns its recorded result. [Decision history](docs/PROTOCOL.md#7-sqlite-plynxplynxdb)
- **Duplicate an idle run**: Use `plynx duplicate <run_id>` or **Duplicate run** in the top toolbar to continue with different answers under a new run ID. [Duplicate and reset](docs/AGENT_GUIDE.md#run)
- **Web UI**: Answer requests and review stage results in Stepper cards or the Graph properties bar. Both views retain drafts while you inspect the run. Graph also provides an editable React Flow canvas for authoring workflows.
- **Scratch Debugging**: Reproduce and fix any failed node in an isolated scratch copy with `plynx run-node <node_dir>`, then resume with `plynx resume <run_id>`.

## Installation

Prerequisites: Python **3.11+** and [uv](https://docs.astral.sh/uv/) (required for isolated third-party Node Packs).

```bash
# Run directly without installing
uvx plynx --help

# Install globally with uv (recommended)
uv tool install plynx

# Or install with pip
pip install plynx
```

See the [release notes and upgrade instructions](CHANGELOG.md) when updating an existing installation.

## Quickstart

Initialize a workspace in any directory:

```bash
mkdir my-project && cd my-project
plynx init
```

Create `workflows/stage_example.yaml` with two stages. The first exposes the message and suffix and features the draft. The second receives the draft through a wire and exposes an ending.

```yaml
version: 1
name: stage_example
stages:
  compose:
    title: Compose message
    inputs:
      - ref: $join.a
        label: Message
      - ref: $join.b
        label: Suffix
    outputs:
      - ref: $join.text
        label: Draft message
  finish:
    title: Finish message
    inputs:
      - ref: $end.b
        label: Ending
    outputs:
      - ref: $end.text
        label: Message
nodes:
  join:
    op: standard_io/text:Concat
    stage: compose
  end:
    op: standard_io/text:Concat
    stage: finish
    inputs:
      a: $join.text
```

```bash
plynx validate workflows/stage_example.yaml
plynx run --non-interactive --set join.a=Hello --set 'join.b=, world' --set 'end.b=!' workflows/stage_example.yaml
plynx runs
plynx ui
```

The unattended run supplies all three editable fields and produces `Hello, world!`. To review the fields at each stage, run `plynx run workflows/stage_example.yaml` in a terminal, or open the workflow in the browser and select **Run**. Enter the required **Message** and review **Suffix**, which defaults to one space. After **Compose message** finishes, check **Draft message** in **Results**, then enter **Ending** and select **Start stage**.

For large videos or datasets, declare a `FileUri` or `DirectoryUri` input to reference data in place. In the browser, paste a path, browse the PLynx server, or upload from your device. [SDK examples](docs/guides/author_pack.md#local-file-and-directory-uris)

### Inspect a run in Graph

Switch to **Graph** to follow dependencies and select a stage or operation to inspect its results. The Structure from Motion demo shown here moves from clip selection through 3D reconstruction to Gaussian splatting. Try the clip-selection checkpoint with the bundled example. [Video Clip Review](examples/workflows/video_clip_review.yaml)

![Completed workflow graph with connected operations grouped into clip selection, 3D reconstruction, and Gaussian splatting](docs/images/plynx-reconstruction-graph.webp)

## Built-in Operations (`standard_io`)

The `plynx` wheel ships with **23 stdlib-only operations** in `standard_io`:

- **`Core / Text & Data`**: `Echo`, `Concat`, `TemplateFormat`, `MathOp`, `JsonExtract`, `JsonMerge`, `CsvSummary`
- **`Core / Files`**: `ReadText`, `WriteText`, `ImportFile`, `ImportDirectory`, `ListDirectory`, `BundleDirectory`, `MarkdownReport`
- **`Core / Interactive`**: `AskChoice`, `AskQuestions`
- **`Core / Agents`**: `AgentPrompt`, `AgentText`, `AgentJson`, `AgentBool`, `StageSupervisor`
- **`Core / Network`**: `HttpGetJson`, `HttpPostJson`

Run `plynx ops --packs`, `plynx ops --pack <pack>`, or `plynx ops <op_id> --json` in any workspace to discover built-in and custom operations progressively.

Use `standard_io/files:ImportFile` or `standard_io/files:ImportDirectory` to share a selected local input across several operations. For a node named `source`, leave its `file` or `directory` input unbound to choose the path at run time, then connect consumers to `$source.file` or `$source.directory`. Use **Browse…** for a local path or **Upload** for a file. The import publishes a snapshot as a workflow artifact.

## Examples (Repository Only)

Run the demos from the root of a full repository checkout with `uv run plynx run examples/workflows/<demo>.yaml`. The example packs under `examples/custom_packs/` use their own `uv.lock` files and the SDK from the checkout. To run the repair demos with their bundled inputs, install and authenticate a supported agent CLI and select its provider in `plynx.yaml`. [Agent CLI setup](docs/guides/agentic_workflows.md)

| Workflow | Primary controls | Featured results | Prerequisites |
| :--- | :--- | :--- | :--- |
| [`stage_example.yaml`](examples/workflows/stage_example.yaml) | Message, suffix and ending | Draft message and final message | Built-in `standard_io` |
| [`foo_or_woo.yaml`](examples/workflows/foo_or_woo.yaml) | Pick foo or woo at a checkpoint | Selected answer, wired from `$pick.choice` to Echo’s `text` input | Built-in `standard_io` |
| [`interactive_wizard_staged.yaml`](examples/workflows/interactive_wizard_staged.yaml) | Choose category and role in one checkpoint, then approve the summary | Markdown summary and onboarding report built from that summary | Built-in `standard_io` |
| [`adaptive_doc_review.yaml`](examples/workflows/adaptive_doc_review.yaml) | Document text, audience and focus areas. With the French preset, the demo asks you to approve a translation repair. | Markdown review brief containing the preferences and document | `language_tools` and a configured agent CLI for translation repair |
| [`maintenance_handoff.yaml`](examples/workflows/maintenance_handoff.yaml) | Ticket export. The bundled sample intentionally triggers repair approval to extract the approved window and owner from handoff notes. | Markdown draft notice | Built-in `standard_io` and a configured agent CLI for the sample repair |
| [`data_bundle_pipeline.yaml`](examples/workflows/data_bundle_pipeline.yaml) | Source CSV with a bundled sample preset | Directory of CSV statistics, merged metadata and release notes, plus a Markdown audit with the file count | Built-in `standard_io` |
| [`generative_art_studio.yaml`](examples/workflows/generative_art_studio.yaml) | Palette, zoom and poster title | Poster framing an edge-enhanced Mandelbrot image | `media_studio` |
| [`video_clip_review.yaml`](examples/workflows/video_clip_review.yaml) | Source video (preset to a bundled nonzero-offset sample) and an interactive start/end clip selector checkpoint | In-place video preview, selected millisecond clip, extracted JPEG frames, and timestamp manifest | `media_studio` and `ffmpeg`/`ffprobe` |
| [`midi_groove_studio.yaml`](examples/workflows/midi_groove_studio.yaml) | Chord progression, drum pattern, bass piano roll, tempo and bars. Presets include 112 BPM and four bars. | Piano roll and mastered WAV | `pedalboard_studio` and `media_studio` |
| [`bach_prelude_c_major.yaml`](examples/workflows/bach_prelude_c_major.yaml) | Source MIDI and tempo, preset to the bundled prelude at 84 BPM | Piano roll and mastered piano WAV | `pedalboard_studio` and `media_studio` |
| [`podcast_producer_macos.yaml`](examples/workflows/podcast_producer_macos.yaml) | Script text and voice. Narration and the transcript preserve the script’s surrounding whitespace. | Mixed WAV and Markdown show notes | macOS with `say`, plus `podcast_studio`, `pedalboard_studio` and `media_studio` |

Stage validators can ask for a missing repair value, reuse a completed artifact and redirect a featured result to a fallback. In Stepper, open **Technical details → Activity** to read the validator report, the operator’s decision and any applied change. [Validator repairs](docs/guides/agentic_workflows.md#collecting-repair-inputs)

### MIDI Groove Studio

Open **MIDI Groove Studio** in the browser and select **Run Workflow**. Set up the groove, then start the run to render a piano roll and a mastered WAV. [MIDI Groove Studio workflow](examples/workflows/midi_groove_studio.yaml)

![MIDI Groove Studio launch form showing chord slots, a drum grid, and settings for 116 BPM and 16 bars](docs/images/midi-groove-setup.webp)

In MIDI Groove Studio, select a **Chord progression** slot and choose a replacement chord, or select **Add chord** and choose a chord to append. In **Open in full**, change the key, use the trash icon labeled **Remove chord**, or paste a progression such as `vi - IV - I - V` and choose **Apply text**. The score plays one chord per bar and repeats the sequence to fill **Bars**.

Click a square in **Drum pattern** to toggle a hit. In **Bass piano roll**, click an empty square to add a one-step note or drag left or right from an empty square to create a held note. Click an existing note to remove it. Drag a note to move it in time or change its pitch. The moved note keeps its length and replaces any notes it overlaps at the destination.

In full view, change either grid’s steps per bar, add or remove drums, or set the bass range to one through four octaves starting at C1. The bass preset uses two octaves. Reducing the grid trims held notes at the new bar boundary and removes notes outside the new range. Save from the Graph editor to keep the patterns and chords in YAML. **Start Run** stays visible below the scrollable inputs and uses the values in the launch form. The demo also runs headlessly with its YAML presets.

Both full grids use the same label width and scroll when their content exceeds the available space. A higher-contrast grid line marks the start of each beat in evenly divided bars. When inspecting submitted patterns, the labels and cells are dimmed and the cells are disabled.

## AI Coding Agents

`plynx init` installs and refreshes two bundled skills under `.agents/skills/` (`plynx-create-workflow` for authoring/debugging workflows and Node Packs, and `plynx-run-workflow` for running, answering checkpoints/gates, and resuming workflows), mirroring them into `.claude/skills/` when `.claude/` or `CLAUDE.md` is present. Run `plynx agent-guide` for the quick reference or choose a section for details.

```bash
plynx agent-guide --section workflow
plynx agent-guide --section pack
plynx agent-guide --section run
plynx agent-guide --section cache
plynx agent-guide --section widgets
plynx agent-guide --all
```

## Documentation

- [Guide: Creating a Workflow](docs/guides/create_workflow.md)
- [Guide: Authoring a Node Pack](docs/guides/author_pack.md)
- [Guide: Setting Up Agentic Workflows](docs/guides/agentic_workflows.md)
- [Guide: Debugging a Failed Node](docs/guides/debug_failed_node.md)
- [User Agent Reference](docs/AGENT_GUIDE.md)
- [Architecture & Invariants](docs/ARCHITECTURE.md)
- [Protocol & Schema Specifications](docs/PROTOCOL.md)

## Development Setup

```bash
git clone https://github.com/plynx-team/plynx.git
cd plynx
uv sync
cd ui && npm ci && npm run build && cd ..

# Launch the local web UI from the workspace (or: uv run python -m plynx.cli ui)
uv run plynx ui

# Run checks, tests, and wheel build
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
uv run python scripts/build.py
```

The build verifies the new wheel before placing the distributions in `dist/`. Older releases can coexist there.

## License

Apache-2.0
