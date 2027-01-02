# PLynx

**PLynx is a local-first workflow engine for Python.** Connect Python operations in YAML and run them from the terminal or browser. Pause to inspect a result, approve the next stage or rerun just the steps affected by a change.

[Website](https://plynx.com/) · [Try the examples](#try-plynx-with-examples) · [Create your first workflow](#create-your-first-workflow) · [Documentation](#documentation) · [Release notes](CHANGELOG.md)

[![PLynx Graph showing three steps that render a Mandelbrot image, enhance its edges and frame it as a poster.](docs/images/generative-art-graph.png)](examples/README.md#generative-art-studio)

[Reproduce this poster](examples/README.md#generative-art-studio) · [Explore the workflow gallery](examples/README.md)

## Key features

- **YAML and Python.** Write reusable operations as `@op` functions or `Op` classes. Workflows connect named inputs and outputs in plain YAML. Review changes to both in Git.
- **Isolated execution.** Each step runs in a separate process and exchanges files and JSON with other steps. Each custom Node Pack has its own `uv` environment, so different packs can use conflicting library versions.
- **Browser UI.** Wire steps together in Graph. Switch to Stepper to review inputs, preview files, answer questions and approve stages.
- **Local storage and reuse.** PLynx keeps run history and cached outputs in `.plynx/`. Resume an interrupted run or duplicate it to try a different input. No database server is required.
- **Optional AI agents.** Coding agents can discover operations and validate the YAML they write. Inside a run, an agent can [propose a repair](#working-with-ai-agents) for you to review.

## Try PLynx with examples

Clone the repository to explore ready-to-run workflows in the browser. You'll need [Git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/) and [npm](https://nodejs.org/) (included with Node.js).

```bash
git clone https://github.com/plynx-team/plynx.git
cd plynx
uv sync
npm --prefix ui ci
npm --prefix ui run build
uv run plynx ui
```

In **Workflows**, select **Graph** next to a demo to inspect its steps and connections, or **Run** to try it with the supplied inputs.

- [`data_bundle_pipeline`](examples/README.md#data-bundle-pipeline) — Package CSV statistics, metadata and release notes into a directory.
- [`generative_art_studio`](examples/README.md#generative-art-studio) — Adjust the palette and zoom of a Mandelbrot poster.
- [`midi_groove_studio`](examples/README.md#midi-groove-studio) — Edit chords, drums and bass, then preview the piano roll and listen to the mix.
- [`video_clip_review`](examples/README.md#video-clip-review) — Select a clip and extract timestamped frames. Requires `ffmpeg` and `ffprobe`.

## Create your first workflow

Turn a JSON document into Markdown release notes using built-in operations. Start in the terminal and approve the draft in the browser.

If you tried the demos, press **Ctrl+C** to stop the server and leave the cloned directory. For a standalone project, install with [uv](https://docs.astral.sh/uv/) and Python 3.11 or later. You can also use `pip install plynx`. Custom packs require `uv`.

```bash
uv tool install plynx
mkdir my-project
cd my-project
plynx init
```

Save this document as [`release.json`](examples/samples/release.json) in `my-project/`.

```json
{"release": {"version": "1.2", "change": "You can now export charts as SVG files."}}
```

Save the [workflow](examples/workflows/release_notes.yaml) as `workflows/release_notes.yaml`. Here, `$source.value_json` passes the extracted `release` object to the template. The report uses `$draft.text` as its body.

```yaml
version: 1
name: Release notes
stages:
  review:
    title: Review the draft
    inputs:
      - {ref: $source.json_file, label: Release JSON}
    outputs:
      - {ref: $draft.text, label: Draft notes}
    require_approval: true
  export:
    title: Generate Markdown
    outputs:
      - {ref: $report.report, label: Release notes}
nodes:
  source:
    op: standard_io/data:JsonExtract
    stage: review
    inputs: {key: release}
  draft:
    op: standard_io/data:TemplateFormat
    stage: review
    inputs:
      template: "Version {version} — {change}"
      values: $source.value_json
  report:
    op: standard_io/files:MarkdownReport
    stage: export
    inputs:
      title: Release notes
      body: $draft.text
```

Validate the workflow and start the run from the terminal.

```bash
plynx validate workflows/release_notes.yaml
plynx run --non-interactive --input source.json_file=release.json workflows/release_notes.yaml
```

The run pauses at `require_approval: true`. With `--non-interactive`, the CLI returns exit code `2` when it needs your input. Open the browser to continue the same run.

```bash
plynx ui
```

Under **Runs**, select **View** on the waiting run. Check **Draft notes** in Stepper, then select **Approve & Continue**. Under **Generate Markdown**, preview or download `report.md`.

![Stepper showing the release.json input, the draft notes and the approval button before Markdown generation.](docs/images/release-notes-stepper.png)

## Working with AI agents

**Author a workflow.** `plynx init` installs skills for [creating](packages/plynx/src/plynx/skills/plynx-create-workflow/SKILL.md) and [running](packages/plynx/src/plynx/skills/plynx-run-workflow/SKILL.md) workflows. A coding agent can read the [YAML rules](docs/AGENT_GUIDE.md#workflow) with `plynx agent-guide --section workflow`, inspect typed inputs and outputs with `plynx ops <op_id> --json`, then check its edits with `plynx validate`.

**Use an agent in a run.** With a [configured agent CLI](docs/guides/agentic_workflows.md), an operation can ask an agent for structured data. A stage validator can also inspect a failure and propose a change to the current run. Set `allow_graph_edits: confirm` on the validator to review the change before it runs. The original workflow file stays untouched.

## Documentation

- [Create a workflow](docs/guides/create_workflow.md) · [Write a Python Node Pack](docs/guides/author_pack.md) · [Debug a failed step](docs/guides/debug_failed_node.md)
- [Architecture](docs/ARCHITECTURE.md) · [YAML, CLI and API reference](docs/PROTOCOL.md) · [Apache 2.0 license](LICENSE)

Run `plynx ops --pack standard_io` to list built-in operations.

See [development checks](AGENTS.md#verification-before-every-commit) for tests and wheel builds.

## When to use another tool

PLynx works best for single-user workflows that run locally and benefit from inspecting intermediate results. If your main requirement is one of the following, consider these alternatives.

| Primary need | Consider |
| --- | --- |
| App integrations and event triggers | [n8n](https://github.com/n8n-io/n8n) or [Kestra](https://github.com/kestra-io/kestra) |
| Internal apps for a team | [Windmill](https://github.com/windmill-labs/windmill) |
| Scheduled production data pipelines | [Airflow](https://github.com/apache/airflow), [Prefect](https://github.com/PrefectHQ/prefect) or [Dagster](https://github.com/dagster-io/dagster) |
| Interactive apps or notebooks | [Streamlit](https://github.com/streamlit/streamlit), [Gradio](https://github.com/gradio-app/gradio) or [marimo](https://github.com/marimo-team/marimo) |
| Visual diffusion workflows | [ComfyUI](https://github.com/Comfy-Org/ComfyUI) |
| Scientific or ML pipelines on clusters | [Snakemake](https://github.com/snakemake/snakemake) or [Metaflow](https://github.com/Netflix/metaflow) |
| Data and model versioning | [DVC](https://github.com/treeverse/dvc) |
