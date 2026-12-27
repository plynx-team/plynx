# Guide: Creating a Workflow

A PLynx workflow is a declarative YAML file describing a directed acyclic graph (DAG) of operations. Place workflows in `workflows/` (or any directory listed under `workflows:` in `plynx.yaml`).

## 1. Minimal Workflow

Create `workflows/greet.yaml`:

```yaml
version: 1
name: Greeting Workflow
nodes:
  generate:
    op: standard_io/demo:Echo
    inputs:
      text: "Hello from PLynx!"
  shout:
    op: standard_io/text:Concat
    inputs:
      a: $generate.text
      b: " Welcome aboard."
```

Key fields:

- **`version: 1`**: Workflow schema version (required).
- **`nodes`**: Mapping of node IDs (`^[a-z][a-z0-9_]*$`) to node definitions.
- **`op`**: Operation identifier in `<pack>/<module>:<Name>` format. Run `plynx ops` to list available ops.
- **`inputs`**: Mapping of port names to values:
  - **Wiring reference**: `$<node_id>.<output_name>` (or `{ from_node: <node_id>, output: <output_name> }`).
  - **Literal**: Any YAML scalar, list, or mapping. For `Path` or `Directory` ports, a string literal is a workspace-relative path.
  - **Escaped `$`**: Prefix a literal string starting with `$` using `$$` (e.g. `$$HOME` evaluates to `$HOME`).

## 2. Unbound Run Inputs (`--set` vs `--input`)

Any required input port omitted from `inputs:` (and without a default in the op definition) becomes an **unbound run input**:

```yaml
version: 1
name: Parametrized Workflow
nodes:
  read_doc:
    op: standard_io/demo:ReadText
    inputs: {}
  prefix_doc:
    op: standard_io/text:Concat
    inputs:
      b: $read_doc.text
```

Supply unbound inputs at runtime:

- **Scalars (`str`, `int`, `float`, `bool`, JSON)**: use `--set node.port=value`.
- **Files and directories (`Path`, `Directory`)**: use `--input node.port=path`.

```bash
plynx run \
  --input read_doc.path=notes.txt \
  --set prefix_doc.a="Summary: " \
  workflows/parametrized.yaml
```

The browser and interactive CLI review the stage's declared inputs and unbound required ports together. At launch, review the first stage. Later forms appear when their stage is ready. Unattended CLI runs use the supplied value, then the authored preset, then the Python default. They exit with code `2` if an input, approval or checkpoint still needs an answer. The API defaults to the same missing-input policy. Set `input_review_mode: "review"` on launch to review editable fields in each stage. [Run API](../PROTOCOL.md#10-rest-api)

To share a snapshot across several steps, add a node named `source` with `standard_io/files:ImportFile` or `standard_io/files:ImportDirectory`. Leave its `file` or `directory` input unbound, then connect consumers to `$source.file` or `$source.directory`. In the browser, use **Browse…** to select a local path or **Upload** to supply a file. To read a large video or dataset in place, use a [local file or directory URI](author_pack.md#local-file-and-directory-uris).

## 3. Stages and Approval Gates

Group nodes into ordered stages using the top-level `stages:` mapping and assign each node via `stage: <stage_id>`. Edges must stay within the same stage or point to a later stage.

Use stage `inputs` and `outputs` lists to expose editable inputs and feature results. Each entry uses `ref: $node.port` for a port in the same stage and an optional `label`. The workflow's `stage-fields` API describes these ports with their Python schemas, operation defaults, and any authored presets. The [stage example](../../examples/workflows/stage_example.yaml) exposes **Message** and **Suffix** in the first stage and **Ending** in the second. Label inputs with what the operator should supply and feature results the operator needs to check or use. Required unbound ports appear after the declared fields. Edit stage declarations in YAML or star a declared port in the operation inspector. Pinning, unpinning, and editing a label preserve the node’s literal. For a file preset, enter its workspace-relative path. Wiring an exposed input removes its declaration. Edit field labels in the operation or stage inspector. Existing workflows can omit stage port declarations and still collect required inputs and list their outputs.

Set `require_approval: true` on a stage to pause the run after all nodes in that stage succeed, before any later stage begins. In the [onboarding wizard](../../examples/README.md#onboarding-wizard), `AskQuestions` collects a project category and role in one checkpoint. The same stage features the resulting Markdown summary for approval. The next stage uses that exact summary as the report body. [View the workflow YAML](../../examples/workflows/interactive_wizard_staged.yaml)

Resolving a stage approval gate:

- **CLI (interactive)**: `plynx run` and `plynx resume` prompt in the terminal to approve or cancel when the stage finishes.
- **CLI (non-interactive / CI)**: `plynx run --non-interactive` exits with code `2` (`WAITING_FOR_USER`).
- **Web UI / REST**: Click **Approve & Continue** under **Needs your attention** in the Stepper card or Graph properties, or call `POST /api/v1/runs/{run_id}/stages/{stage_id}/approve` with the open approval's `occurrence_id`.

## 4. Validating and Running

Always validate statically before running:

```bash
plynx validate workflows/greet.yaml
```

Static validation checks YAML schema, DAG cycles, op existence, port wiring, type/media compatibility, stage ordering and port declarations, unguarded `SideEffect.WRITE` nodes (emitting a warning if no `require_approval: true` gate precedes an external write), and missing `uv.lock` files.

Run, inspect, and view in the UI:

```bash
# Run in-process
plynx run workflows/greet.yaml

# Run non-interactively (exits 2 if blocked on checkpoint or stage gate)
plynx run --non-interactive workflows/greet.yaml

# Bypass cache (e.g. after changing an environment variable used by an op)
plynx run --no-cache workflows/greet.yaml

# List runs or inspect one run
plynx runs
plynx runs <run_id>

# Launch local Web UI (http://127.0.0.1:8080)
plynx ui
```


## 5. Previewing Inputs and Inspecting a Run

See how [Graph shows the steps that produce a data bundle](../../examples/README.md#data-bundle-pipeline) and how [Stepper lets you select a video interval](../../examples/README.md#video-clip-review).

In the editor, open Stepper to preview each stage’s **Inputs** with authored presets and Python defaults. The preview follows the current draft, including unsaved edits, and flags validation errors on affected stages. Click **Run Workflow** to edit the first stage’s values and choose whether to force a re-run. The browser asks for later stage values when those stages are ready.

In Stepper, the stage needing attention opens on its own. Stages with ready results also open automatically. **Inputs** shows values as text after submission, including whitespace labels such as **1 space**. **Outputs** shows featured results in declaration order and displays text, image, and supported audio previews inline. Use **Preview** for the full artifact and **Download** to save it. Press Escape or close the preview to return focus to its button. If a stage has no featured outputs, the first available operation output appears on the card. Expand **View all outputs** for the rest.

Both sections use the same columns. In a narrow pane, each label appears above its value. In Graph, choose the stage in the properties bar or select one of its operations. The run ID stays visible across views. Unsubmitted answers and uploads stay with the open request while you inspect that run.

Expand **Technical details** in a Stepper card. Select an operation or its validator under **Operations** to open its properties. The inspector opens beside the cards, or below the operation list in a narrow workspace. **Inputs** shows bindings in a draft and recorded values and known sources in a run. **Outputs** lists the operation’s ports. Selecting a run operation in Stepper or Graph also opens its stdout and stderr in the bottom pane, with attempt separators. **View failure logs** opens stderr directly.

**Activity** shows warnings, validator reports and decisions. Follow an operation link to inspect the producer. Previous answers and approvals appear in request arrival order. **Stage settings** shows configured approval and validator policies. In Graph, expand **History** in the stage properties to review the recorded decisions.
