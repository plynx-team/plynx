# Protocol (PLynx v2.5.0)

Exact formats. Code must match this file. Change this file first, then the code, in the same commit. Schema version of every JSON manifest: `"schema": 1`.

## 1. Conventions

- Run ID: `YYYYMMDD_HHMMSS_<6 hex>` in UTC, e.g. `20261116_201500_a1b2c3`. It is the SQLite key and the run directory name. CLI accepts any unique prefix.
- Node ID: `^[a-z][a-z0-9_]*$` for user-declared nodes. At runtime, stage validators use the reserved ID `__stage_validator__<stage_id>` (`RUNTIME_NODE_ID_PATTERN`). Stage ID: `^[a-z][a-z0-9_]*$`, or `[a-zA-Z0-9][a-zA-Z0-9_-]*` when a validator is attached (see 2).
- JSON files: UTF-8, no BOM, `\n` newlines. Written atomically.
- Paths inside a node's manifests are relative to that node's directory (`.plynx/runs/<run_id>/nodes/<node_id>/`), use `/`, and never contain `..` or a drive letter. Paths in SQLite and `run_manifest.json` are relative to the workspace root.
- Times: UTC float seconds.
- Hash: lowercase hex SHA-256.

## 2. `workflow.yaml`

```yaml
version: 1
name: foo_or_woo               # optional, default: file stem
description: ""                # optional
concurrency: 4                 # optional
max_injected_nodes: 3          # optional cumulative dynamic-splice budget per run
agent:                         # optional workflow-level agent defaults
  provider: default            # AgentProvider
  model: ""                    # optional model override
  max_injected_nodes: 3        # optional alias when grouped under agent:
stages:                        # optional
  ask:
    title: "1. Ask"            # optional, default: stage id
    require_approval: false    # optional, default false
    validator:                 # optional StageValidatorSpec (runs as __stage_validator__ask)
      op: standard_io/agent:StageSupervisor
      mode: on_anomaly         # ValidatorMode: on_anomaly | on_failure | always
      allow_graph_edits: confirm # GraphEditPolicy: confirm | auto | forbidden
      inputs:
        prompt: "Inspect anomalies."
nodes:
  pick:
    op: standard_io/interactive:AskChoice
    title: "Pick one"          # optional display override
    stage: ask                 # optional; default stage id "main", title "Workflow"
    inputs:
      question: "foo or woo?"
      options_csv: "foo, woo"
  echo:
    op: standard_io/demo:Echo
    stage: print
    inputs:
      text: $pick.choice
```

For example, the following workflow exposes an optional suffix and features the resulting message.

```yaml
version: 1
name: stage_example
stages:
  compose:
    title: Compose message
    inputs:
      - ref: $join.b
        label: Suffix
    outputs:
      - ref: $join.text
        label: Message
nodes:
  join:
    op: standard_io/text:Concat
    stage: compose
```

Rules:

- `op` is `<pack>/<module>:<Name>` (see 3). `Name` is a class name or a decorated function name.
- `stages.<stage_id>.inputs` and `outputs` are optional, ordered lists of `{ ref: "$node.port", label?: str }`. The list determines port direction, and the label defaults to the port name. Each reference must name a declared port on a workflow node in that stage and be unique within its list. An exposed input may be absent from the node's `inputs` mapping or have a literal there as its preset. A reference to another node makes the port ineligible. A port name shared by an input and an output can appear in both lists.
- Existing version 1 YAML can omit both lists. Stage declarations are preserved in workflow documents and run snapshots. They add no DAG edges or cache key components. Existing run input collection and CLI overrides continue to apply.
- `stages.<stage_id>.validator`: optional stage-end supervisor (`StageValidatorOp` or `AgentOp`). Scheduled as reserved node `__stage_validator__<stage_id>` depending on all regular nodes in `<stage_id>`. `mode` defaults to `on_anomaly`; `allow_graph_edits` defaults to `confirm`.
- `nodes.<id>.allow_graph_edits`: optional `GraphEditPolicy` override (`forbidden | confirm | auto`), valid only on `AgentOp` nodes (defaults to the op class `ALLOW_GRAPH_EDITS`).
- `nodes.<id>.meta`: optional provenance mapping `{ injected_by?: str, reason?: str, superseded_by?: str }` written into `workflow.snapshot.yaml` when an agent or outer harness splices or supersedes nodes at runtime.
- `inputs` is one map for every port of the op (the old parameter/input split is gone). A value is one of:
  - a **reference**: the string `$<node_id>.<output_name>`, or the mapping `{ from_node: <node_id>, output: <output_name> }`;
  - a **literal**: any YAML scalar, list or mapping. Relative paths for `Path`, `Directory`, `FileUri`, and `DirectoryUri` inputs resolve from the workspace root.
  - an **escaped string**: a string starting with `$$` stands for the literal string with one `$` removed.
  - Any other string starting with `$` is a validation error.
- A port with no value and no default is a **run input**. Supply it with `--set` or `--input`, or answer the input form when its stage is ready.
- A stage listed in `stages:` keeps its order. Stage labels used only on nodes get the order of first appearance. Edges must stay in the same stage or go to a later stage.
- Graph coordinates live in the layout sidecar. Unknown top-level, stage, or node keys are a validation error.
- YAML is read and written with `ruamel.yaml` so comments and key order survive UI edits.

### Static validation warnings (`plynx validate` / `POST /workflows/validate`)

Non-blocking issues return `severity: "warning"` (`plynx validate` still exits `0`):

| Check | Attribution | Condition |
|---|---|---|
| Stage input count | `stage_id` | `len(stages.<id>.inputs) > 6` (recommend `1–4` primary run inputs; keep optional knobs on node/port defaults) |
| Stage output count | `stage_id` | `len(stages.<id>.outputs) > 3` (recommend `1–2` primary deliverables; secondary outputs stay under *View all outputs*) |
| Stage field label | `stage_id` | `label` in `stages.<id>.inputs` or `outputs` contains `\n`/`\r` or exceeds `40` characters (recommend `<= 28` chars) |
| Unbound required input | `node_id` | Required node or validator port (`default is None`) is unset in YAML and `run_inputs`. A `FileUri` or `DirectoryUri` port listed in stage `inputs` is not reported |
| Empty URI preset | `node_id` | A `FileUri` or `DirectoryUri` input listed in stage `inputs` has an empty or whitespace literal. Remove the line |
| Unguarded external write | `node_id` | `SideEffect.WRITE` node lacks a preceding `require_approval: true` stage gate after non-local upstream producers |
| Raw `str` path output | `node_id` | Custom op output (`path`, `*_path`, `*_filepath`, `*_dir`) uses `str` instead of a typed CAS `Path` / `Directory` alias |
| Pack hygiene | `null` | Isolated custom pack lacks `uv.lock`, or `[project].description` is missing, placeholder, multiline, or `> 140` chars |

`FileUri` and `DirectoryUri` literals on nodes and stage validators are checked for format only, so a workflow stays portable. These are errors: an empty or whitespace literal on an input that no stage lists, unless `run_inputs` supplies the value (`--set`, `--input` or `inputs` of `POST /runs`), and a malformed reference (a scheme other than `file`, an invalid `file://` URI, a relative drive path or a network share). The path does not have to exist. `null` on a nullable port is valid. Superseded nodes are not checked.

Layout sidecar `workflows/.<name>.layout.json` (UI-owned, engine ignores it, copied into the run snapshot; viewport coordinates are stored locally in the client):

```json
{ "schema": 1, "nodes": { "pick": { "x": 0, "y": 0 } } }
```

The optional `stage_positions` map uses the same `{x, y}` coordinates, keyed by stage ID. It stores the top-left position of empty stages placed from the Draft Graph canvas. Frames for populated stages follow their member nodes. Auto layout recomputes both.

## 3. Op declaration subset (static AST extraction)

The registry reads Python source with `ast`. It never imports pack code. Anything outside this subset marks the op `invalid` (with a reason). `plynx validate` reports it.

Class form:

```python
from pathlib import Path
from typing import TypedDict
from plynx_sdk import Op

class Concat(Op):
    """Join two strings.

    Supports joining arbitrary strings with an optional delimiter.
    """                                # cleaned docstring (inspect.cleandoc) = description
    TITLE = "Concat text"              # required, str literal
    CATEGORY = "Text / Basic"          # optional literal, default "Uncategorized"
    CACHEABLE = True                   # optional literal bool, default True (False when SIDE_EFFECTS = SideEffect.WRITE)
    SIDE_EFFECTS = SideEffect.NONE     # optional SideEffect or str literal ("none" | "read" | "write"), default "none"

    class Outputs(TypedDict):
        text: str

    def run(self, a: str, b: str = " ") -> Outputs:
        """Run concatenation.

        Args:
            a: First string to join.
            b: Second string to join (appended to `a`).
        """
        return {"text": a + b}
```

Function form:

```python
from plynx_sdk import op

class ConcatOut(TypedDict):            # module-level TypedDict in the same file
    text: str

@op(title="Concat text", category="Text / Basic", cacheable=True, side_effects="none")
def concat(a: str, b: str = " ") -> ConcatOut:
    return {"text": a + b}
```

- `@op(...)` arguments are literals. A single return annotation that is not a `TypedDict` (e.g. `-> str`) means one output named `result`.
- External side-effect metadata (`SIDE_EFFECTS` / `side_effects`): Declarative author contract (not OS/network sandboxing) classifying external consequence as `SideEffect.NONE` (`"none"`, pure local `workdir/`), `SideEffect.READ` (`"read"`, external read-only query or LLM call), or `SideEffect.WRITE` (`"write"`, external state mutation or real-world action). Setting `SIDE_EFFECTS = SideEffect.WRITE` defaults `CACHEABLE` to `False`; combining `WRITE` with `CACHEABLE = True` is invalid (`valid: false` in the registry and an `error` in `plynx validate`). `plynx validate` emits a `warning` when a `WRITE` node lacks an upstream `require_approval: true` stage gate after its non-local upstream producers.
- Port annotations allowed:
  - Primitives: `str`, `int`, `float`, `bool`, `dict`, `list`, `Path`, `Directory`.
  - Choices: `Literal["val1", "val2", ...]` (from `typing`; values must be str or int literals; yields `options` in registry).
  - Bounded numbers: `Annotated[int, Range(min, max, step=1)]` and `Annotated[float, Range(min, max, step=...)]` (from `plynx_sdk`; arguments are numeric literals, `step` optional; yields `min`, `max`, `step` in registry).
  - Media files: `Annotated[Path, Media("<mime>")]`, aliases from `plynx_sdk.types` (`PdfFile`, `AudioWav`, `MidiFile`, `MarkdownFile`, `JsonFile`, `ImageFile`, `CsvFile`, `TextFile`), module-level aliases defined in the same file as `Name = Annotated[Path, Media("<mime>")]`, `Name = Literal[...]`, or `Name = Annotated[int | float, Range(...)]`.
  - URLs: `Url` from `plynx_sdk` is `Annotated[str, Media("text/uri-list")]`. It is registered with `type: "str"` and `media: "text/uri-list"`. URL ports accept wires to and from plain `str` ports.
  - `FileUri` and `DirectoryUri` from `plynx_sdk` are string annotations for local references. The optional `uri_kind` field is `"file"` or `"directory"` on their input schemas. They accept string output wires. `Annotated[FileUri, Media("video/*")]` filters file pickers by MIME type. Server Browse infers MIME from filename extensions.
  - Optionals: `X | None` / `Optional[X]` of any of the above.
- Defaults are literals. Port names are `snake_case`.
- Variadic operations: An op can declare `ALLOW_EXTRA_INPUTS = True` (class form) or `@op(..., allow_extra_inputs=True)` (function form). Variadic inputs are declared via typed keyword arguments `**extra: <Type>` (e.g. `**tracks: AudioWav`). When enabled, the workflow engine accepts arbitrary named input ports matching `<Type>`.
- Agent operations (`AgentOp` and `StageValidatorOp` subclasses): Default `ALLOW_EXTRA_INPUTS = True`, `SIDE_EFFECTS = SideEffect.READ`, `agent_role = "agent" | "validator"`, and `ALLOW_GRAPH_EDITS = GraphEditPolicy.FORBIDDEN` (`AgentOp`) or `GraphEditPolicy.CONFIRM` (`StageValidatorOp`), exposed as `allow_graph_edits` on `OpEntry`. Subclasses may omit `def run()` (Choice A), inheriting `prompt_file: MarkdownFile | None = None`, `prompt: str = ""`, `provider: AgentProviderLiteral = "default"`, `model: str = ""`, and `**extra: Any`, or declare an explicit `def run(...)` (Choice B) with mandatory typed ports alongside standard agent ports (`StageValidatorOp` defaults `Outputs` to `{ summary: str }`). Inheritance from any base class outside `Op`, `AgentOp`, and `StageValidatorOp` or computed metadata is not supported.

Port type vocabulary (`type`): `str`, `int`, `float`, `bool`, `json` (`dict` or `list`), `file` (`Path`), `directory` (`Directory`).
- `options`: list of allowed scalar literals for `Literal[...]`, or `null`.
- `suggestions`: optional list of freeform autocomplete strings (e.g. `plynx.yaml` `agent.models` on `AgentOp` `model` ports), or `null`.
- `required` means the Python parameter has no default. `nullable` indicates that the annotation or Python default accepts `None`.
- `min`, `max`, `step`: numeric bounds for `Range(...)`, or `null`.
- `media`: MIME string or `null`. A `file` port with `media` accepts a wire from a `file` output with the same `media` or `null`.

URI inputs accept absolute paths, workspace-relative paths, and absolute local `file://` URIs with an empty authority or `localhost`. PLynx checks existence and kind and passes a canonical, percent-encoded URI string. It resolves symlinks and uses filesystem metadata to validate the reference. Content stays in place, with no recursive scan, blob ingestion, or run-directory copy. Pass a local or mounted drive path on Windows. UNC paths and remote URI schemes are unsupported. Call `plynx_sdk.path_from_file_uri` to obtain a native `Path`.

Registry entry (served by `GET /api/v1/ops`, cached in `.plynx/registry_cache.json` keyed by `schema`, `plynx_version`, source, mtime and pack declaration signature):

```json
{
  "id": "standard_io/text:Concat", "pack": "standard_io", "module": "text", "name": "Concat",
  "kind": "class", "title": "Concat text", "category": "Text / Basic", "cacheable": true,
  "side_effects": "none",
  "description": "Join two strings.\n\nSupports joining arbitrary strings with an optional delimiter.",
  "inputs": [
    {
      "name": "a", "type": "str", "media": null,
      "options": null, "min": null, "max": null, "step": null,
      "required": true, "default": null,
      "description": "First string to join."
    }
  ],
  "outputs": [{ "name": "text", "type": "str", "media": null, "description": "" }],
  "allow_extra_inputs": false,
  "extra_inputs_type": null,
  "source": "builtin_packs/standard_io/src/standard_io/text.py",
  "valid": true, "error": null
}
```

### Named JSON ports

A pack exports named records and widgets from its top-level `types.py`. Discovery reads AST and package asset paths. A declaration uses these Python forms:

```python
# clips/types.py
from typing import TypedDict

from plynx_sdk import Widget, value_type


def validate_clip(value: dict, context: dict) -> None:
    if not 0 <= value["start_ms"] < value["end_ms"]:
        raise ValueError("end_ms must follow start_ms")


@value_type(version=1, validator=validate_clip, example={"start_ms": 1200, "end_ms": 3400})
class ClipRange(TypedDict):
    start_ms: int
    end_ms: int


clip_editor = Widget(
    value=ClipRange,
    versions=[1],
    views={
        "mini": {"html": "assets/mini.html", "editable": False},
        "full": {
            "html": "assets/full.html",
            "css": "assets/view.css",
            "js": "assets/view.js",
            "editable": True,
        },
    },
)
```

- Declare records as top-level total classes with the single base `TypedDict`. Use direct imports of `TypedDict`, `value_type` and `Widget` under these names. Fields are required annotations of `int`, `float`, `bool`, `str`, a union of these primitives using `|`, an earlier record, or `list[T]` of a supported field type. Primitive unions use a JSON Schema `type` array. Shapes are closed and acyclic.
- Use the three shown decorator keywords. The version is a positive integer and the example is a JSON literal matching the record. The validator references an earlier synchronous module-level Python function taking the value and a separate read-only context argument. Discovery records its import reference. Executing domain validators belongs to checkpoint and input submission.
- A widget assignment requires the three shown keywords and accepts an optional `context` keyword containing a JSON object literal. Its value references an earlier named record. Its versions list contains positive integers. At least one of `mini` and `full` must exist. Each view requires a boolean `editable` and a package-relative HTML path, with optional CSS and JS paths. All paths use forward slashes, stay inside the import package and point to files with the corresponding extension.
- Import declarations with `from clips.types import ClipRange, clip_editor` (or `from .types import ...` in a sibling module). Local import aliases are supported. Bind a single port with `Annotated[ClipRange, clip_editor]`. Use bare `ClipRange` for generic editing. A named record return has one output, `result`. In an ordinary `Outputs(TypedDict)`, each field names one port, so `clip: ClipRange` yields one output named `clip`.
- Each typed port has wire type `json`. Its `value_type` carries `id` (`<pack>:<class>`), `version`, `json_schema`, `example` and `validator`. Its optional `widget` carries `id` (`<pack>:<assignment>`), `value_id`, `versions`, `views` and `context` (empty by default). Typed inputs accept a matching name and version on a wire. An inline mapping must match the schema. Both paths carry the same 1 MiB-limited JSON scalar and deliver a Python dictionary.
- The input's Python default applies only when the value is absent. Explicit empty collections remain saved values. Examples document the schema. Read-only context is separate from all three.
- At authoring time an unresolved type, renderer, asset or incompatible binding is a discovery error. For inspection, a saved scalar remains readable when its old widget ID or schema version has no installed renderer. The registry returns no renderer for that lookup, and the host falls back to the saved value and schema.

### Sandboxed widget bridge (`plynx.widget.v1`)

Built-in and custom packs mount widget views through one contract. Standalone HTML file artifacts keep their separate report viewer (`/view`, `/view/report`, and `HtmlPreviewer`).

- **Asset lookup:** `GET /widgets/{pack}/{name}/{view}?value_id=<id>&version=<int>` (`view` in `mini | full`) resolves `<pack>:<name>` through `PackRegistry.resolve_widget` and returns `WidgetAssetBundle` (`{ widget_id, value_id, version, view, editable, html, css, js }`). Missing, uninstalled, or version-incompatible renderers and missing packaged files return `404 widget_not_found`.
- **Frame isolation:** Each mounted view runs inside `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` (`srcdoc`, opaque origin) with `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'`. When a review occurrence declares artifact `sources`, `img-src` and `media-src` additionally allow only that server's `/api/v1/artifact-grants/` prefix while `connect-src` remains `'none'`.
- **Scoped channel:** Every `postMessage` envelope is a plain object carrying `protocol: "plynx.widget.v1"`, a per-frame `instance_id`, a field or occurrence `binding_id`, and `type`. The host verifies `event.source === iframe.contentWindow`, `instance_id`, and `binding_id`, discarding stale, cross-frame, or malformed messages.
- **Messages and lifecycle:**
  - Widget to host: `ready` (frame ready for state), `draft` (`{ value }`, proposed JSON record update), `resize` (`{ height }`, preferred content height as a nonnegative integer in CSS pixels), `escape` (forwarded by the host bridge from full dialog frames), `renew_artifacts` (request fresh media grants when a token expires), and `error` (`{ message }`, runtime renderer failure). A bundled `window.plynxWidget` helper (`onInit`, `onUpdate`, `onTeardown`, `setDraft`, `fitContent`, `renewArtifacts`, `deferReady`, `ready`, `error`) emits `ready` after script startup unless deferred or faulted, traps uncaught errors as `error`, and runs teardown cleanup.
  - After initialization the bridge observes the document body and includes the frame padding in `resize` messages. Call `fitContent(element)` to measure a specific element's border box plus the frame and body padding. Calling it again replaces the observed element. The host accepts resize messages from ready frames and applies the [widget height limits](UI_STYLE.md#pack-widget-styling-api-v1).
  - Host to widget: `init` on `ready`, `update` on external value/permission/theme/grant changes, and `teardown` before unmount. `init` and `update` carry `{ payload: { value, has_value, default_value, has_default, context, view, editable, theme, styling, artifacts } }`.
  - The host supplies the widget declaration's `context` and overlays binding context, such as the frozen context of a typed checkpoint, by top-level key. This metadata is for rendering. Named input validators receive the supplied scalar inputs as validation context. Checkpoint validators receive the occurrence's frozen context.
  - `theme` is `"day" | "night"`. `styling` is the read-only object `{ version: 1, color_scheme: "light" | "dark", tokens: Record<string, string> }`. Its keys in `tokens` are public CSS variable names with resolved values. The host injects the initial style before pack markup and applies updated styling to the same document root before calling pack update listeners. See [Pack widget styling API v1](UI_STYLE.md#pack-widget-styling-api-v1) for token names and compatibility.
  - Unmount sends `teardown`, removes host message listeners, aborts pending loads, pauses and detaches `<audio>`/`<video>` elements inside the frame, and clears `srcdoc`.
- **Value precedence and permissions:** Saved or draft values resolve before presets, suggestions, and Python defaults using property presence, preserving `false`, `0`, `""`, and empty collections (`[]`, `{}`). `context` is frozen read-only metadata, and `artifacts` exposes only declared source handles. SQLite and manifests persist CAS descriptors or a frozen `FileUri` descriptor in `typed.sources`; on open or `renew_artifacts`, the host calls `POST /runs/{id}/reviews/{occurrence_id}/grants` and populates short-lived, read-only `url` (or directory `entries[].url`) and `expires_at` fields on those declared handles. Effective editability is `view.editable && host_editable`; the host ignores `draft` messages whenever effective editability is `false`. Local playback and UI gestures stay out of the draft and never submit.
- The bridge payload's `value` already incorporates that precedence. Use `has_value` to tell an explicit value from an initial default or suggestion, and `has_default` to tell whether a default was supplied. For a runnable example, see the [RGB review](AGENT_GUIDE.md#widgets).
- **Host actions and view matrix:** Only the host renders **Submit** for checkpoints (retaining the draft and displaying field errors on HTTP 422/409/503) or uses the enclosing workflow Save / stage Start action for inputs. Wired graph inputs remain wires.
  - `mini` + `full` mounts `mini` inline and shows **Open in full**. By default, both views share the host draft.
  - An editable `full` view with `confirm_edits: true` buffers `draft` messages in its dialog. **Accept** applies the local value to the host draft. **Cancel** discards it. Closing a changed dialog asks for confirmation.
  - `full`-only: shows a compact record summary inline alongside **Open in full**.
  - `mini`-only: mounts `mini` inline without **Open in full**, adding the generic schema editor beside `mini` when editing is allowed and `mini.editable` is `false`.
  - Read-only inspection (completed runs, recorded ports, stage outputs, and decision history) shows **Open in full** whenever `full` exists.
  - Missing, incompatible, or failed renderers fall back to the generic value/schema editor or read-only value display.

## 4. Node Pack layout

A pack is a directory containing `pyproject.toml` and (for isolated third-party packs) `uv.lock`. Its directory name equals its top-level import package (`standard_io`). Source is at `src/<pack>/` or `<pack>/`. `<pack>/<module>:<Name>` imports `<pack>.<module>` and reads `<Name>`. Dependencies: `plynx-sdk` and the pack's own libraries. Never `plynx`. Stdlib-only built-in packs (`standard_io`) have no third-party dependencies, ship without `uv.lock`, and run directly using the active Python interpreter. Custom packs should set `[project].description` in `pyproject.toml` to a concise single-line summary (`<= 120` chars); `plynx validate` and `plynx ops --packs` emit non-blocking warnings for missing, placeholder, multi-line, or `> 140`-char pack descriptions, and `plynx validate` also warns when custom ops declare raw `str` path-like output ports (`path`, `*_path`, `*_filepath`, `*_dir`).

Native commands can be exposed as binaries, links, or launchers under the workspace's `.plynx/tools/<pack>/bin/`. Users or agents prepare this directory locally. PLynx never installs or builds these tools. Python dependencies stay in the pack's `uv` environment. See [the pack authoring guide](guides/author_pack.md#native-commands) for setup and documentation conventions.

## 5. IPC between engine and child

Command (engine to child), cwd = `<node_dir>/workdir`:

For isolated packs:

```text
uv run --frozen --project <pack_dir> python -m plynx_sdk.harness --op <pack>.<module>:<Name> --dir <abs node_dir>
```

For stdlib-only built-in packs (such as `standard_io`):

```text
<sys.executable> -B -m plynx_sdk.harness --op <pack>.<module>:<Name> --dir <abs node_dir>
```

Environment: host environment (restricted by `env_passthrough` when set) + `.env` + `PYTHONUNBUFFERED=1`, `PYTHONUTF8=1`. Isolated packs also receive `UV_PROJECT_ENVIRONMENT=<workspace>/.plynx/envs/<pack>-<hash>`. Direct built-in packs receive `PYTHONPATH=<pack_src>` and `PYTHONDONTWRITEBYTECODE=1` so wheel-bundled packs stay read-only. For `@op` functions the harness finds the function by name.

After environment provisioning, the runner prepends the absolute `.plynx/tools/<pack>/bin/` directory to the inherited `PATH` with the platform path separator if the directory exists. This applies to CLI and UI runs and scratch `plynx run-node` replay. `uv` retains its interpreter selection. The inherited `PATH` remains available for fallback, the parent environment stays unchanged, and each pack sees only its own added directory. Operations can use `shutil.which()` to resolve commands in the child.

### `inputs.json` (engine writes)

```json
{
  "schema": 1,
  "inputs": {
    "a":   { "kind": "scalar", "value": "hello" },
    "cfg": { "kind": "scalar", "value": { "k": 1 } },
    "doc": { "kind": "file", "path": "inputs/doc/resume.pdf", "sha256": "…", "size_bytes": 1234 },
    "frames": { "kind": "directory", "path": "inputs/frames", "tree_sha256": "…" }
  },
  "checkpoint_answers": { "cp_0": "foo", "cp_1": { "role": "ML", "skills": ["python", "sql"] } },
  "allow_graph_edits": "confirm"
}
```

- `scalar` holds `str | int | float | bool | dict | list`, at most 1 MiB serialized. Larger data must be a file.
- `checkpoint_answers` values are a `str` for `checkpoint()` and an object `{question_id: str | list[str]}` for `checkpoint_batch()`.
- `allow_graph_edits` is optional (`GraphEditPolicy`: `"forbidden" | "confirm" | "auto"`); omitted when unset on deterministic ops.
- Files and directories are materialized read-only (hard link, else copy) under `inputs/<port>/<original_filename>`.

### `outputs.json` (harness writes, only on success)

```json
{
  "schema": 1, "started_at": 1731800000.1, "finished_at": 1731800001.4,
  "outputs": {
    "text":   { "kind": "scalar", "value": "hello " },
    "report": { "kind": "file", "path": "workdir/report.md", "media": "text/markdown" },
    "frames": { "kind": "directory", "path": "workdir/frames" }
  },
  "warnings": ["Detected non-English document (lang=fr)"]
}
```

The harness checks that returned keys equal the declared outputs and that paths exist inside `workdir/`. `warnings` lists the messages from `self.warn(message)` (or `plynx_sdk.warn(message)` in `@op` functions) in call order. `warn()` is non-fatal: the op keeps running and may still exit 0. The field is optional when reading and defaults to `[]`.

### `result.json` (engine writes after ingest; the durable record)

The engine hashes each output, moves it into the blob store, and writes:

```json
{
  "schema": 1, "status": "SUCCESS", "cache_key": "…", "cache_hit": false,
  "started_at": 1731800000.1, "finished_at": 1731800001.4,
  "outputs": {
    "text":   { "kind": "scalar", "value": "hello " },
    "report": { "kind": "file", "sha256": "…", "size_bytes": 10, "media": "text/markdown", "filename": "report.md" },
    "frames": { "kind": "directory", "tree_sha256": "…", "entries": [ { "path": "0001.png", "sha256": "…", "size_bytes": 99 } ] }
  },
  "warnings": ["Detected non-English document (lang=fr)"]
}
```

`warnings` is copied from `outputs.json`, is stored in `CACHE_INDEX.result_json`, and is kept on cache hits.

`tree_sha256` = SHA-256 of the UTF-8 text made of one line `"<sha256> <path>\n"` per entry, sorted by `path`. `result.json` is also what `CACHE_INDEX.result_json` stores.

### `checkpoint.json` (harness writes on interrupt)

```json
{ "schema": 1, "checkpoint_id": "cp_0", "question": "foo or woo?", "options": ["foo", "woo"], "allow_freeform": false, "questions": [ { "id": "default", "header": "", "question": "foo or woo?", "options": ["foo", "woo"], "multi_select": false, "allow_freeform": false } ] }
```

`checkpoint_id` is `cp_<n>`, `n` = index of the `checkpoint()` or `checkpoint_batch()` call in this attempt, from 0. If `checkpoint_answers` has the id, the call returns the answer. Otherwise it writes `checkpoint.json` and raises `CheckpointInterrupt` (a `BaseException`).

- `plynx_sdk.checkpoint(question, options=None, allow_freeform=False) -> str` (also `self.checkpoint(...)`) asks one question. `questions` holds one item with id `default`, mirrored in the top-level `question`, `options`, and `allow_freeform`. The answer is a string.
- `plynx_sdk.checkpoint_batch(questions) -> dict[str, str | list[str]]` (also `self.checkpoint_batch(...)`) asks several questions in one pause. Each item is a `CheckpointQuestion` or a dict with `id` (required, `[A-Za-z_][A-Za-z0-9_]*`, unique, `default` is reserved), `question` (required), `header` (default `""`), `options` (default `[]`), `multi_select` (default `false`), `allow_freeform` (default `true`). The top-level `question` is `""` and `options` is `null`. The answer maps every question id to a `str` (`multi_select: false`) or a `list[str]` (`multi_select: true`). Every question must be answered, unknown ids are rejected, and when a question has `options` and `allow_freeform` is false each value must be one of the options.
- `questions` is optional when reading a manifest. A manifest without it (written by v2.0.0) is read as one `default` question built from the top-level fields.

A named record can use `checkpoint_typed(question, record, *, widget=None, context={}, sources=(), suggestion=None)` as an SDK function or an `Op` method. Bind an optional widget with `Annotated[Record, widget_decl]` or `widget=widget_decl` (or `<pack>:<name>`). The optional `typed` object in the interrupt contains the declaration ID, version, JSON schema, validator reference, context, source port names, draft suggestion, and optional `widget_id`. The scheduler resolves source ports to materialized artifact identities, resolves `widget` (`WidgetSpec` or `null`) from the registry, and adds the operation and its source/dependency digests. SQLite schema 9 stores this request in `checkpoints.typed_json` and decision history.

An explicitly declared, bound `FileUri` port becomes a file handle in `state.artifacts`. The server records the canonical URI from the execution input and captures device, inode, size, modification time and change time at checkpoint creation. The widget receives a filename and renewable URL. Requests identify the source by occurrence and port. A symlink used to select a file is resolved at input materialization. Retargeting that symlink leaves the original target selected. The server verifies metadata at renewal and verifies the opened file descriptor before streaming. A removed or inaccessible source returns `404 artifact_not_found`. A replacement or detected in-place edit returns `409 artifact_changed`. A transfer that already opened the original file can finish after a rename. Files must remain stable while being read. No source content digest or preview copy is created. `DirectoryUri` and ordinary string ports are ineligible.


An answer file uses `{"review.cp_0":{"$typed":{"start_ms":1200,"end_ms":3400}}}`. The replay manifest uses the same envelope under `cp_0`. The reserved key is outside the batch question ID grammar. The terminal prompt accepts the bare JSON record. POST to the normal checkpoint answer route with `{"occurrence_id":"…","typed":{"start_ms":1200,"end_ms":3400}}`. Submit only the proposed record. A missing answer leaves the occurrence open even when a suggestion exists.

The bundled `standard_io/color:AskRgbColor` op accepts an optional `reference`
PNG input. When supplied, the review declares that port in `sources` so its
full view can read it through the occurrence's artifact grant.

The host checks shape and the 1 MiB JSON scalar limit, then invokes the validator in the pack interpreter with the frozen context. Validators may raise `ValueError("value.field: reason")` for a field error (HTTP 422). Validator crashes return HTTP 503 with `validator_error`. The ten-second timeout returns HTTP 503 with `validator_timeout`. The store rechecks revision, occurrence and state before committing. An identical retry succeeds and a conflicting or retired submission returns HTTP 409. Replaying returns the Python record and includes the accepted answer in the node cache key. On revision drift, resume archives the affected attempts, supersedes their checkpoints and reruns the changed roots with cache lookup disabled.

The harness includes optional `run_title` in `outputs.json` and `checkpoint.json` when an operation requests a title. The engine copies it into `result.json` and replays it on cache hits. All three manifests omit the field when it is null.

### `agent_turns.json` (`AgentOp` / `StageValidatorOp` writes inside `nodes/<node_id>/`)

```json
{
  "schema": 1,
  "turns": [
    {
      "turn_index": 0,
      "provider": "cursor",
      "model": "gpt-5",
      "session_id": "chat_abc123",
      "status": "needs_input",
      "prompt_summary": "Compare CV against job description...",
      "started_at": 1731800000.1,
      "finished_at": 1731800008.4,
      "questions": [
        {
          "id": "role",
          "header": "",
          "question": "Target track?",
          "options": [
            "ML",
            "Backend"
          ],
          "multi_select": false,
          "allow_freeform": true
        }
      ],
      "user_answers": {
        "role": "ML"
      },
      "fingerprint": "63aa1c4229982a18e6569cf654bdc598262d72d16aeaae71ae0aa0b2f3fcc924"
    }
  ]
}
```

Each turn stores the `fingerprint` of its request. The key is omitted for turns recorded before fingerprints existed. Before each turn, `AgentOp` computes the fingerprint and returns a recorded turn in 0 tokens when one matches. Otherwise it calls the provider and appends a turn with the next `turn_index`. Recorded turns are never removed or reordered.

The fingerprint is a SHA-256 of canonical JSON with:

- the prompt text, including the content of `prompt_file`, the task inputs and the generated output schema
- the earlier questions and answers of the same conversation
- `provider` and `model`, only when set on the node's own inputs (a binding or `--set`) or passed by the operation's code instead of its input. Values inherited from `plynx.yaml`, the workflow, `--agent-provider` or `--agent-model` are left out, so changing them keeps recorded turns
- for a stage validator, these parts of `stage_context.json`: `mode`, `allow_graph_edits`, `completed_output_refs` in sorted order, `workflow_snapshot_yaml`, and the `op`, `status`, `error`, `warnings` and `outputs` of each node. Run IDs inside `.plynx/runs/<run_id>` paths are masked

The absolute node directory is replaced with a marker, so a duplicated run replays its turns. A `Path` input inside the node directory also counts by the content of its file or directory. A `Path` outside it, and any path passed as a string, counts by name only.

`resume_session_id` is not part of the fingerprint, because a duplicated run clears session IDs. An operation that continues a session through `agent_turn(...)` without `user_answers` must repeat the relevant earlier output in its prompt or inputs.

A lookup starts at `next_turn` from `repair_replay.json` (0 when absent). It skips turns that are `failed`, have no fingerprint or were already returned in this attempt. It prefers the turn after the previous one, then takes the first match. Two equal requests in one attempt therefore keep separate answers.

The engine passes the node's own values to the child in `PLYNX_AGENT_OWN_CONFIG`, a JSON object with optional `provider` and `model`. When the variable is missing, the SDK uses the resolved provider and model.

After a `checkpoint_batch()` exit `10`, the replayed turn takes its answers from `inputs.json` and the conversation continues via `--resume <session_id>`. If another provider recorded that session, `AgentOp` starts a new session and adds the earlier questions and answers to the prompt.

Before each provider call, `AgentOp` writes `workdir/turn_schema.json` and reads `workdir/turn_output.json` (falling back to CLI `stdout` JSON). Turns may include optional `"warnings": [...]` (forwarded to `self.warn()`) or `"status": "failed"` with `"error": "..."` (raising `RuntimeError` so the node exits `1` `FAILED` cleanly). A resume after a failed turn calls the provider again.

### `stage_context.json` (engine writes inside `nodes/__stage_validator__<stage_id>/`)

Before launching a Stage Validator subprocess, the engine writes `stage_context.json` containing `"schema": 1`, `run_id`, `stage_id`, `stage_title`, `mode`, `allow_graph_edits`, `max_injected_nodes`, `nodes` (per-node `op`, `status`, `cache_hit`, `attempt`, `error`, `warnings`, `outputs` with 2 KiB text previews, and 100-line `stdout_tail` / `stderr_tail`), `completed_output_refs` (available regular node outputs across stages), `workflow_snapshot_yaml`, `packs` (`[{ pack, op_count, description }]`), and compact `registered_ops` (`[{ id, pack, category, side_effects, allow_extra_inputs, inputs, outputs, summary, agent_role? }]`, with `name`, `type`, `media` on ports and `required` on inputs. Input entries also retain applicable `nullable`, `options`, `min`, `max` and `step` constraints for repair answers). `AgentOp` summarizes this context automatically into the prompt and directs agents to `plynx ops <op_id> --json` when full port metadata is needed.

### `graph_patch.json` (`AgentOp` / `StageValidatorOp` writes inside `nodes/<node_id>/`)

```json
{
  "schema": 1,
  "reason": "**Translate before summarizing** because the summary step expects English.\n\nEvidence: `pick.choice` is in French.",
  "add_nodes": {
    "translate_fr": {
      "op": "demo_pack/ops:TranslateFr",
      "stage": "ask",
      "inputs": { "text": "$pick.choice" }
    }
  },
  "rewire_inputs": {
    "echo": { "text": "$translate_fr.text" }
  },
  "retarget_stage_outputs": [
    { "stage": "ask", "from": "$pick.choice", "to": "$translate_fr.text" }
  ]
}
```

The optional ordered `retarget_stage_outputs` list replaces featured output refs in place. In the example, `ask.outputs` already features `$pick.choice`. Each `from` must match one original declaration in that stage. Its `to` must resolve to an active output in the same stage and satisfy the original port's type and media compatibility rules. The declaration keeps its position and display label, including an implicit port-name label. Rewiring a consumer and retargeting a featured result are separate edits.

A validator binds required inputs for injected work in the active stage before proposing the patch. It can wire an existing artifact using `$node.port`. A future stage can collect unbound values at its input gate. A validator needing a human value emits a `needs_input` turn with a batch question such as `{"id":"suffix","question":"Which suffix should appear?","repair_input":"standard_io/text:Concat.b"}`. The optional `repair_input` identifies the registered destination Op and port. The SDK checks the answer against its type, choices and numeric constraints. It repeats invalid fields with their errors and passes the accepted answers to the next turn. Use the destination JSON type in the patch literal. A fresh file or directory upload requires a stage input form. The validator reports this limitation before requesting repair approval.

Use one short sentence for the repair decision and why it is needed. Add one brief source evidence line when it helps the operator decide. The web UI renders basic Markdown in confirmation, Agent Turns, and node provenance, with links and images shown as text. The confirmation card and Agent Turns offer expandable graph change details. The CLI and stored patch records retain the original reason text.

When a child exits `0` with `graph_patch.json` present:
- `GraphEditPolicy.FORBIDDEN`: the engine rejects the attempt (`FAILED`).
- `GraphEditPolicy.CONFIRM` / `AUTO`: the engine quiesces all active worker subprocesses, validates the candidate `workflow.snapshot.yaml` against all 4 mutation guardrails (`plynx validate`, `PENDING`-only / immutable `SUCCESS` nodes, Lineage Preservation `U -> [New Subgraph] -> V`, and cumulative `max_injected_nodes`), opens a `["Approve Patch", "Ignore", "Reject"]` checkpoint when policy is `CONFIRM` (or when `AUTO` attempts to inject any `SideEffect.WRITE` node), writes the updated `workflow.snapshot.yaml` (leaving `workflows/<name>.yaml` untouched) on `"Approve Patch"`, continues without applying changes on `"Ignore"` (unless the stage has an unrepaired failure), fails the validator and run on `"Reject"`, archives `graph_patch.applied.json` (or `graph_patch.ignored.json` / `graph_patch.rejected.json`), and reloads `graphlib.TopologicalSorter`.

The run owner writes the validated candidate and its original snapshot digest to `.patch-application.json` before replacing the snapshot. Resume finishes an interrupted application when the snapshot matches either version. Each applied patch commits a `dag_changed` occurrence with outcome `applied` and source `approval` or `auto`. A confirmed patch shares the approval's occurrence ID. Automatic applications receive a fresh occurrence ID in the patch journal. The receipt is unique per run, kind and occurrence. Rejected proposals and failed applications retain their decisions. Only a completed application produces a receipt. Older runs retain the history originally recorded.

The node's `repair_replay.json` stores the next turn and checkpoint indices and the completed nodes its validator has handled. A subsequent repair can ask a new question and propose a separate patch. Stepper and Graph show **DAG changed** from the committed receipt.

### `progress.json` (engine writes from `progress` frames)

One object, such as `{"desc":"Reviewing videos","n":120,"total":400,"unit":"it","postfix":"","started_at":1731800000.1,"updated_at":1731800840.5}`. All keys are required and unknown keys are invalid. `total` is `null` when unknown. `n` and `total` are finite numbers. `started_at` is when the bar was created and `updated_at` is when the frame was sent, both in Unix seconds. The SDK truncates `desc`, `unit` and `postfix` to 200 characters.

The engine sets `PLYNX_PROGRESS=1` next to `PLYNX_LOG_MUX=1`. When both are set, `plynx_sdk.progress` in the harness sends this object as a frame, `\x1ePLYNX:progress:<json>`, on FD 1. Without `PLYNX_PROGRESS` it writes only its log lines, because an older engine would log the frame as text. `plynx run-node` removes both variables.

- **Reported bar:** one per process, the oldest open bar that has not reached its total, or the newest open bar when all have. Nested bars are not reported. Bars that run one after another replace each other.
- **Rate:** at most two frames per second across all bars. The first is sent at once and a timer sends a waiting update. An update still waiting when the operation returns is sent then.
- **Log lines:** plain `stdout` lines for the reported bar at its start, at most every 30 seconds while it changes, and at its end, such as `Reviewing videos: 120/400 (30%), 14m elapsed`.

The engine replaces `nodes/<node_id>/progress.json` atomically with each valid frame and ignores an invalid one. Frames are not written to any log. The file is removed when a new attempt starts and kept when the attempt ends, so a failed or canceled node keeps its last count. A reset archives it with the node directory, and duplication copies it for unfinished nodes. Progress is not part of the cache key, `result.json`, the blob store or SQLite.

### Saved items (`plynx_sdk.saved_items`)

`saved_items(total=None)` returns a `SavedItems` object for finished items of a batch operation. Call it once per operation, in its main process. Later calls return the same object and add their `total`.

| Method | Effect |
|---|---|
| `items.key(*parts)` | SHA-256 of the JSON-like parts that identify an item. The other methods accept only such keys |
| `key in items` | Whether the item is finished |
| `items.save_json(key, value)` | Save a JSON value and return it as `load_json` will |
| `items.load_json(key)` | Return the value, or raise `KeyError` |
| `items.save_file(key, path)` | Keep a finished file. A file inside the node directory is hardlinked and becomes read-only. Other files are copied |
| `items.load_file(key, dest)` | Hardlink the file to `dest`, or copy it where links are unsupported. Replaces `dest` and returns it. Raises `KeyError` without a file |

One key holds a JSON value or a file, not both. Write each saved file to its own path and do not change it afterwards. Before a new attempt of a node that has `items.json`, the engine removes the read-only hardlinks from `workdir/`, so the attempt can write the same paths.

**Items hash.** `sha256("plynx-items-1\n" + <canonical JSON of the parts>)`. The parts are named digests: `operation`, `code` and `dependencies` (`op_entrypoint`, `file_sha256` and `uv_lock_sha256` of section 6), `input <port>` for each input, and `graph edit policy` when it is not `forbidden`. A file or directory input uses its content hash, and a scalar the SHA-256 of its canonical JSON. Checkpoint answers are not included. For an operation with an agent, `provider` and `model` count only when set on the operation itself (`PLYNX_AGENT_OWN_CONFIG`), not when they come from `plynx.yaml`, the workflow, the CLI or the environment. The cache key does not change. A `FileUri` or `DirectoryUri` counts by its path only. The items hash is computed after the pack environment is built, so it includes a `uv.lock` that the first build creates.

**Folder.** `.plynx/cache/items/<items_hash>/`, created by the helper on first use:

- `<key>.json`: `{"provider", "model", "value"}`, or `<key>.file` with `<key>.meta`: `{"provider", "model"}`. These are the resolved `provider` and `model` inputs, or `null`.
- `owner.json`: `{"run_id", "node_id", "hash", "token"}` of the node that opened the folder last. `token` is new each time.
- `.tmp.*`: an unfinished write. An item counts only under its final name. The helper removes leftovers when it opens the folder.

**Environment.** The engine sets `PLYNX_ITEMS_DIR` to the folder and `PLYNX_ITEMS_CONTEXT` to a JSON object with the run and node IDs, node and workspace directories, hash, parts, resolved provider and model, and the owner token that the node can replace. Without them, as in unit tests and `plynx run-node`, each call returns an empty temporary folder. Stage validators do not receive them, because the hash does not cover the stage context.

**`nodes/<node_id>/items.json`.** Written by the helper on first use and as items are saved or found, such as `{"schema": 1, "folder": ".plynx/cache/items/<items_hash>", "shared": true, "hash": "…", "parts": { "code": "<16 hex>", "input prompt": "<16 hex>" }, "total": 400, "done": 100}`. `folder` is relative to the workspace root. `done` counts the different items that this attempt found or saved. A save updates it at once. Found items are grouped and written within about 0.5 seconds, so the count is also correct while the operation works on its next item or after a kill. `total` is `null` when a call did not give one. When the hash differs from the one in the previous `items.json`, the helper logs a line such as `Saved items: items of the earlier attempt are not reused. Changed: code, input prompt`.

A failed or canceled operation card in Graph or Stepper shows `done` and `total`, such as "100 of 400 done", or `done` alone when `total` is `null`. A card with a progress bar shows only the bar.

**Two nodes with the same hash.** The helper locks `<items_hash>.lock` beside the folder until its process exits. When the lock is taken, or the owner is another node that is `RUNNING`, `BUILDING_ENVIRONMENT` or `WAITING_FOR_USER`, the node uses the private folder `nodes/<node_id>/items/`. It keeps using that folder while the hash stays the same.

| Action | Saved items |
|---|---|
| Resume after a failure, cancel or answer | Kept |
| New run with the same hash | Kept, unless another active node owns them |
| Reset of an upstream node | Kept while the hash stays the same, also after an earlier reset of the node itself |
| Changed code, dependencies or input | Another hash, so another folder |
| Reset of the node itself | The folder moves to `attempts/<reset_id>/items/`. The next attempt starts empty |
| New `plynx run --no-cache` | Emptied once, before the first attempt of the node |
| Success of a cacheable node | Deleted after the result is in the node cache. Kept when `done < total` or `total` is `null`, because the result can be partial and a new run asks again. Kept when another node owns the folder |
| 14 days without use | Deleted at the end of any run and by `plynx clean`, which uses its `--days` |
| `cache.max_size` exceeded | Deleted at the end of a run, least recently used first, after all unused blobs |

**Cleanup.** Opening the folder and saving or loading an item count as use. Cleanup never deletes a folder that is locked, or whose owner is `RUNNING`, `BUILDING_ENVIRONMENT` or `WAITING_FOR_USER`, or `PENDING` in a run that is `RUNNING` or `WAITING_FOR_USER`. It checks this again while it holds the lock. It renames the folder to `<items_hash>.deleted` first, so a folder is deleted as a whole. If Windows refuses because a file is open, the next cleanup tries again. An interrupted deletion is also finished then. Private items are deleted after success or with their run, and archived items with their run.

### Child exit codes

| Exit | Files | Node status |
|---|---|---|
| 0 | `outputs.json` present and valid | `SUCCESS` |
| 10 | `checkpoint.json` present and valid | `WAITING_FOR_USER` |
| 1 | op raised; traceback on stderr | `FAILED` |
| 2 | harness/protocol error (bad input, missing op, bad outputs) | `FAILED` |
| any other, or killed by a signal not sent by the engine | | `FAILED` |
| engine sent the kill (cancel, timeout) | | `CANCELED` |
| 0 without `outputs.json`, or 10 without `checkpoint.json` | | `FAILED` (`protocol error`) |

### Protocol enums (`plynx_sdk.protocol`)

All are `enum.StrEnum`; use the members instead of raw strings. `ui/src/api/types.gen.ts` mirrors the API-visible ones.

| Enum | Values |
|---|---|
| `AgentTurnStatus` | `completed`, `needs_input`, `propose_patch`, `failed` |
| `GraphEditPolicy` | `forbidden`, `confirm`, `auto` |
| `ValidatorMode` | `on_anomaly`, `on_failure`, `always` |
| `SideEffect` | `none`, `read`, `write` |
| `AgentProvider` | `default`, `claude`, `cursor`, `codex`, `gemini`, `opencode`, `goose`, `aider`, `custom`, `mock` |

## 6. Cache key

```text
cache_key = sha256("\n".join([
  "plynx-cache-1",
  op_entrypoint,        # "<pack>/<module>:<Name>"
  file_sha256,          # source and package data digest
  uv_lock_sha256,       # pack dependency digest ("" if neither file is present)
  inputs_hash,
  params_hash,
]))
```

- `file_sha256` is SHA-256 of the UTF-8 manifest of `<pack-relative POSIX path>:<SHA-256 of file bytes>` entries, sorted by path and joined with `\n`. The manifest includes the op source, transitive intra-pack static imports, ancestor package initializers, and bundled non-Python package data. With no pack directory, or when the source lies outside the pack, use SHA-256 of the op source bytes.
- Static imports resolve from `<pack>/src` when it exists or from `<pack>` otherwise. The walk follows absolute and relative imports at any AST depth, including imports from package initializers. A star import from a package includes its immediate child modules. Unparseable source files contribute their raw bytes.
- Bundled data comes from package directories under `src/` or from the named package directory in a flat layout. In a flat layout without a named package directory, data comes from subdirectories with `__init__.py`. Loose files at the import root are excluded. Hidden paths, `__pycache__`, `*.egg-info`, bytecode, and the pack-root `build/`, `dist/`, and `tests/` directories are excluded from the scan.
- `uv_lock_sha256` is SHA-256 of the UTF-8 lines `pyproject.toml:<SHA-256 of file bytes>` and `uv.lock:<SHA-256 of file bytes>`, in that order and joined with `\n`. Include only files that exist. An explicit lock path takes precedence over `<pack>/uv.lock`.
- Pack scans, import edges, and file hashes are memoized for the current scheduler execution. Each new run or resume starts with a fresh memo.
- `inputs_hash` = sha256 of canonical JSON (sorted keys, separators `,` `:`, no ASCII escaping) of `{port: sha256 | tree_sha256}` for every file and directory port (from a reference or a literal path).
- `params_hash` = same canonical JSON of `{port: value}` for every scalar port, plus `"__checkpoint_answers__": {...}` when answers exist and `"__allow_graph_edits__": "<policy>"` when `allow_graph_edits` is non-`forbidden`.
- URI ports contribute the resolved URI string to `params_hash`. Changes to file contents or directory entries at the same URI can reuse a cached result. Use `CACHEABLE = False` for operations that require fresh reads and `plynx run --no-cache` to bypass a lookup.
- Stage Validators (`__stage_validator__<stage_id>`) are never stored in `cache_index`, but are skipped in 0ms (`cache_hit = true`, `attempt = 0`) when every active stage node and every explicit input producer hit the cache and the stage has zero warnings, or skipped (`cache_hit = false`, `attempt = 0`) when `ValidatorMode` trigger rules (`on_anomaly` / `on_failure`) are not met.
- Dynamic imports such as `importlib.import_module()`, pack-local and host binaries, environment variables, system time, and network state are outside the hash. A binary change can reuse a stale result. Start a fresh `plynx run --no-cache` to bypass cache lookup.
- A pending node can use cache lookup when its op is `CACHEABLE = True`. Selected reset roots bypass lookup across checkpoint interruptions until they succeed. A missing blob turns a lookup into a miss.
- Early cutoff falls out of the formula: downstream keys depend on output hashes, not on upstream keys.

Run titles are display metadata and are excluded from the cache key.

## 7. SQLite (`.plynx/plynx.db`)

Pragmas on every connection: `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`. The current schema has `PRAGMA user_version = 9`. Versions 1 through 8 upgrade in place. Runs that predate review mode use `missing`. Migration preserves existing gate IDs and assigns IDs to older gates.

```sql
CREATE TABLE runs (
  id TEXT PRIMARY KEY, parent_run_id TEXT, duplicating_child_id TEXT, workflow_path TEXT NOT NULL, workflow_sha256 TEXT NOT NULL,
  status TEXT NOT NULL, title TEXT, run_inputs_json TEXT NOT NULL DEFAULT '{}',
  input_review_mode TEXT NOT NULL DEFAULT 'missing', input_sources_json TEXT NOT NULL DEFAULT '{}',
  launch_hash TEXT, owner_pid INTEGER, owner_token TEXT, owner_kind TEXT, handoff_token TEXT, handoff_pid INTEGER,
  cancel_requested INTEGER NOT NULL DEFAULT 0, pinned INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL, error TEXT
);
CREATE TABLE node_runs (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, node_id TEXT NOT NULL,
  status TEXT NOT NULL, cache_hit INTEGER NOT NULL DEFAULT 0, cache_key TEXT,
  attempt INTEGER NOT NULL DEFAULT 0, exit_code INTEGER, error TEXT,
  bypass_cache INTEGER NOT NULL DEFAULT 0, warnings_json TEXT,
  started_at REAL, finished_at REAL, PRIMARY KEY (run_id, node_id)
);
CREATE TABLE checkpoints (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, node_id TEXT NOT NULL,
  checkpoint_id TEXT NOT NULL, occurrence_id TEXT NOT NULL, question TEXT NOT NULL, options_json TEXT, allow_freeform INTEGER NOT NULL DEFAULT 0,
  questions_json TEXT, typed_json TEXT,
  answer TEXT, created_at REAL NOT NULL, answered_at REAL,
  PRIMARY KEY (run_id, node_id, checkpoint_id)
);
CREATE TABLE stage_gates (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, stage_id TEXT NOT NULL,
  occurrence_id TEXT NOT NULL, fields_json TEXT NOT NULL DEFAULT '[]',
  kind TEXT NOT NULL DEFAULT 'approval' CHECK (kind IN ('input','approval')),
  status TEXT NOT NULL CHECK (status IN ('WAITING','APPROVED')),
  created_at REAL NOT NULL, decided_at REAL, PRIMARY KEY (run_id, stage_id, kind)
);
CREATE UNIQUE INDEX idx_gate_occurrence ON stage_gates (occurrence_id);
CREATE TABLE decisions (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, occurrence_id TEXT NOT NULL, kind TEXT NOT NULL,
  request_json TEXT NOT NULL, outcome TEXT NOT NULL, answer_json TEXT,
  source TEXT, input_sources_json TEXT, decided_at REAL, submission_hash TEXT,
  PRIMARY KEY (run_id, sequence), UNIQUE (run_id, kind, occurrence_id)
);
CREATE TABLE reset_input_fields (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, stage_id TEXT NOT NULL,
  ref TEXT NOT NULL, PRIMARY KEY (run_id, stage_id, ref)
);
CREATE TABLE cache_index (
  cache_key TEXT PRIMARY KEY, result_json TEXT NOT NULL, created_at REAL NOT NULL, last_accessed_at REAL NOT NULL
);
```

Gate kinds:
- `approval`: Opened when all nodes in a stage with `require_approval: true` reach `SUCCESS`. Pauses execution before any later stage begins. Approved via `POST /runs/{id}/stages/{stage_id}/approve` (or terminal prompt).
- `input`: The run persists `input_review_mode`. In `review` mode each eligible stage with editable fields waits for one submission. In `missing` mode (the API default), a stage waits only for absent required values. Both modes resolve stage values using the precedence in section 10. An empty stage form needs no gate.
- Each open gate has an opaque `occurrence_id` scoped to its run, stage and kind. Read it from run state or the opening event and echo it to the matching endpoint. An identical retry returns the original receipt. A conflicting, mismatched or canceled request returns 409. An invalid form returns 422 with `error.fields` keyed by `node.port`. The gate stays open and no values change.

SQLite assigns each request a per-run sequence when it opens. The same write transaction saves the frozen form and its checkpoint or gate. Answering commits the resolution, answer and effective stage inputs together. A checkpoint keeps its SDK replay key `node_id.checkpoint_id`. Cancellation closes all open occurrences. Resume issues fresh IDs for canceled requests and preserves earlier answers. A superseded node's open checkpoint also closes.

`GET /runs/{id}` returns `decisions` in request arrival order. Each entry has an occurrence ID, kind, owner, label, frozen questions or fields, creation time, decision time and outcome (`open`, `answered`, `canceled`, `superseded` or `applied`). Single answers are strings, batches are keyed by question ID, approvals are `true`, and stage input answers map port keys to effective values. `source` identifies the submitting interface when known. `input_sources` preserves provenance for each stage value. SSE request and resolution events tell clients to refresh run state. Event sequence numbers and decision sequence numbers are independent.

In Graph or Stepper, selecting a run operation opens its properties. The top toolbar shows available actions for the current view and selection. **Reset Operation** adds or removes the selected operation from the run's reset draft. The draft lives in memory and follows the run between Graph and Stepper. The preview lists affected consumers and validators, stages that will reopen input review or approval, and external writes. The operation's **Reset parameters** section uses the preview's input schema and last effective values. Select **Edit Parameters** to inspect unconnected inputs on a pending operation without adding a reset root. Affected operations appear as `PENDING` without their previous results, cache hits or warnings. Input edits carry an **Inputs edited** label. The saved state changes only on **Save**.

**Save** applies the confirmed plan and leaves the run idle. A plan with external writes requires a separate acknowledgement. **Retry** on a `FAILED` or `CANCELED` run and **Resume Run** otherwise both resume the run, which continues every unfinished operation. Either button with a draft opens a choice. **Save & Retry** or **Save & Resume** starts execution only after Save succeeds. **Discard** in the toolbar or the dialog removes the draft and shows the saved run, as does reloading the page. **Cancel** closes the dialog and keeps the draft. A failed save retains the draft. Refresh the preview after a stale-plan error. Retrying the same confirmation after a lost response returns the existing receipt when the save committed. Find decisions that affected an operation under **Reset receipts** in its properties.

Graph opens the stage panel on resume. Select **Inputs required** to review the form and choose **Start stage**, or **Approval required** to review results and choose **Approve & Continue**. Checkpoints and approvals appear under **Needs your attention** in their owning stage. It uses the decision sequence when the snapshot includes the request. An SSE notification may supply a newly opened request before the next snapshot. Batches submit one answer while other open requests remain independently answerable. Stepper lists resolved requests and applied changes by sequence under **Technical details → Activity**. Graph exposes the same decision records in **History**. A repair approval and a successfully applied change have separate records.

Schema 5 adds nullable operation and handoff fields to `runs`. An active operation has an `owner_token` and `owner_pid`. Its `owner_kind` is `resume`, `auto_resume`, `scheduler`, `reset`, `duplicate` or `rename`. Release clears the matching claim. Migrated running and waiting rows with only a live PID retain ownership until that scheduler exits.

At completion, the scheduler commits the terminal status to SQLite, appends the final `run_status` event, then releases its claim. A caller claiming a terminal run while its scheduler or resume owner finishes retries until release or timeout. It leaves the handoff fields untouched and checks operation eligibility on acquisition.

Schema 6 initializes existing node rows with `bypass_cache = 0` and an empty `reset_input_fields` table. Upgrading a schema 4 or 5 run preserves its ID, prior decisions and completed results.

Schema 8 adds nullable `runs.title`. Existing runs start untitled. Rename uses an idle-run claim and can take over from a live waiting scheduler. After the claim releases, submitting a checkpoint answer or stage decision can resume the run.

A reset requires an idle pending, waiting, failed, canceled or successful run. Any running node or environment build prevents acquisition. A live waiting scheduler can reserve the handoff for one reset caller (`handoff_token`, `handoff_pid`). Checkpoint answers, stage submissions and cancellation cannot change the run during reset or the handoff. The engine recomputes the plan under the claim and rejects a stale confirmation before applying changes.

Decision history is backfilled when upgrading from SQLite schema versions 1 through 3. Migrated entries have `historical_detail: "partial"`. Migration orders surviving rows by their recorded creation time and breaks ties by kind and occurrence ID. It recovers fields, answers, and ownership from the stored rows and run snapshot where available. Unknown details are null or empty. A legacy approval can be retried when its recorded decision proves the same answer. Legacy input submissions without an original payload fingerprint cannot be verified as identical.

The run-state response also includes `recorded_ports`. Each entry names a node, port and direction. The run's saved inputs supply `submitted` values. Materialized inputs and results, including cache hits, supply `consumed` and `produced` protocol values. A declared output with no result is `never_produced`. A completed node missing its result manifest has `unavailable` detail. A recorded file or directory whose content is missing from CAS is `cleaned_up` and retains its recorded digest. The projection reads run manifests and CAS metadata. Environment variables and logs are excluded.

## 8. Run directory

```text
.plynx/runs/<run_id>/
  run_manifest.json          { schema, run_id, parent_run_id?, title, workflow_path, workflow_sha256, plynx_version, created_at, run_inputs, input_review_mode, input_sources }
  workflow.snapshot.yaml     exact bytes executed (updated via ruamel.yaml on accepted dynamic graph patches)
  .workflow.baseline.yaml    immutable initial workflow snapshot at run creation (used for drift & budget checks)
  .workflow.accepted.yaml    last engine-validated snapshot (used to validate outer-agent edits on plynx resume)
  .workflow.inherited.yaml   accepted snapshot at duplication, used to discount inherited drift
  layout.snapshot.json       only if the sidecar exists
  .node-reset.json           archive inventory during reset or crash recovery
  events.jsonl               append-only event log (section 9)
  logs/<node_id>.stdout.log      append-only; "--- attempt N ---" line between attempts
  logs/<node_id>.stderr.log
  logs/<node_id>.combined.jsonl  append-only ordered JSONL ({ seq, ts, source, text, turn_index?, provider?, status?, attempt? })
  nodes/<node_id>/
    inputs.json  stage_context.json  checkpoint.json  agent_turns.json  graph_patch.json  outputs.json  result.json
    progress.json            last progress state of the attempt, when the operation reports one
    items.json               folder and count of saved items, when the operation uses them
    items/                   private saved items, when another node uses the shared folder
    inputs/<port>/<filename>
    workdir/
    attempts/<reset_id>/     prior active manifests, materialized inputs and work files
```

Blob store: `.plynx/cache/blobs/<first 2 hex>/<sha256>`, mode read-only. Link order: `os.link`, then `shutil.copy2` on any `OSError`.

For harnessed node executions, the engine sets `PLYNX_LOG_MUX=1`, `PLYNX_PROGRESS=1` and `PYTHONUNBUFFERED=1`. The SDK harness frames `stdout`, `stderr`, 1-line `agent` turn summaries and `progress` states (section 5) on FD 1 with `\x1ePLYNX:<stdout|stderr|agent|progress>:` (escaping literal `\x1e` in user text), and the engine demultiplexes fixed-size pipe chunks into clean `stdout.log`/`stderr.log` plus append-only `logs/<node_id>.combined.jsonl` with monotonic `seq`. Retries and post-reset resumes append a `source: "attempt"` entry (`--- attempt N ---`) continuing `seq` and incrementing `attempt` past prior attempts. Duplicated runs copy `logs/` including `combined.jsonl`.

### Node reset

`plynx.engine.reset.plan_reset(store, registry, run_id, node_ids=(), overrides=...)` reads an idle run (not `RUNNING` and with no `RUNNING` or `BUILDING_ENVIRONMENT` nodes) and returns a `ResetPlan`. It uses `.workflow.accepted.yaml` and checks its digest against `runs.workflow_sha256`. Older runs can use `workflow.snapshot.yaml` when the accepted file is absent and the digest matches. A pending patch application must finish before the run can be previewed.

`roots` contains the minimal unique selected IDs, omitting selected ordinary nodes that are already data descendants of another selected root. `pending_edits` lists edited pending nodes outside the selected roots. Together they determine the affected graph. `downstream_nodes` contains other active ordinary nodes reached through output references. `validators` contains additional affected runtime validators (outside `roots` and `pending_edits`) that own an affected stage or reference an affected output. The plan groups the affected stage fields that need an answer again in `stage_input_fields`, lists affected stages requiring approval in `stage_approvals`, and names each affected write in `external_writes` as `{node_id, op}`. The roots, downstream nodes, and writes are sorted by node ID. Validators, fields, and approvals follow workflow stage order, with fields in stage form order.

Supply roots, `overrides`, or both. Overrides map `node.port` to typed JSON values. Only unconnected inputs on pending nodes or nodes in the reset plan are editable. The planner uses the accepted graph and current operation schemas. It never reads new wiring from the source workflow or writes either YAML file.

The preview maps each editable key to its current `InputPortSpec` in `editable_inputs`. The `prefill` map gives the value before edits, in order of precedence from saved run input, recorded scalar, snapshot literal and Python default. File and directory values use saved or authored paths or defaults. An absent key means no value. Explicit null, false, zero, empty strings and empty collections remain values. The separate `overrides` map contains the proposed edits. The new fields are optional in generated TypeScript for clients reading older responses.

`plan_id` hashes the plan, overrides, relevant port schemas and observed run state, including the accepted snapshot digest, node attempts, inputs, and decisions. Recompute the plan for the same run and selection and compare identifiers before using a preview. A changed identifier requires a fresh preview.

`apply_reset(store, registry, run_id, node_ids, plan_id, overrides=..., acknowledged_writes=...)` uses the confirmed plan ID as its reset ID. Under the reset claim, it writes `.node-reset.json` with the archive inventory, overrides and their sources before moving any entries. Each prior node directory's active contents move into `nodes/<node_id>/attempts/<reset_id>/`. The shared folder of saved items of a selected root moves there as `items/`, unless another active node owns it. Other affected nodes keep their saved items, including a private `items/` folder. Run logs remain append-only. Recovery finishes outstanding moves and recognizes a committed reset by its unique `node_reset` decision. Retrying the same confirmation returns that decision.

The SQLite commit clears affected node results, attempt counters and active checkpoints, marks the nodes `PENDING`, and sets `bypass_cache` to 1 on selected roots. A later reset that reaches such a node only as a downstream node, after it was attempted, sets 2: the node still bypasses the cache, but keeps the items it saved since its own reset. Success sets 0. The decision stores `reset.roots`, `reset.affected_nodes`, `reset.external_writes` and `reset.cleared_inputs`, with provenance in `input_sources`. A reset does not change inputs: `run_inputs_json` and `input_sources_json` keep every value and source, and only `overrides` overwrite their own keys, with `cli` or `api` origins. `reset.cleared_inputs` and the decision's `input_sources` are empty. Receipts from earlier versions can list values removed then. The receipt includes `reset.overrides` and `reset.override_sources`. Superseded occurrences retain their frozen questions, answers, provenance and original answer times. A re-asked SDK checkpoint key receives a fresh occurrence ID. Recovery synchronizes the run manifest from SQLite before removing the journal.

`stage_input_fields` lists the stage form fields of affected nodes that need an answer again:

- a saved value that is no longer valid, such as a deleted folder. The reset still applies and keeps the value.
- in a stage that already has an input gate, a field with no saved value that is required without a preset, or has an empty URI preset.

The planner does not check the preset of a stage form field that has no saved value. A stage that was never reached asks as usual. An invalid preset or saved value on an input that no stage form lists, and an invalid override, still reject the plan.

An answered input gate is retired only when its stage has queued fields, so other stages resume without asking. An open input gate keeps its occurrence and frozen fields. Fields it does not cover are queued and get their own form after it. Queued field refs in `reset_input_fields` require review. In `review` mode, nothing is queued for a stage without an input gate, because it asks for every field. A `*` ref, written by earlier versions, restores the full stage form. Replacement paths must exist. Affected approvals open again after stage completion.

Reset preserves the title. A duplicate starts untitled.

A reset leaves the same run `PENDING`, with its terminal time, error and cancellation cleared. A `run_status` event announces the pending state. Only explicit resume starts execution. Unrelated pending requests keep their occurrence IDs.

After a reset, CLI and API resume bypass cache lookup for selected roots through checkpoint pauses and retries until success. Other pending cacheable nodes can reuse matching results, including consumers whose input content is unchanged. Before a run’s first reset, CLI resume skips shared cache lookup for pending nodes. Reset agents start a new provider session in a fresh work directory. Affected validators evaluate the new stage results using their configured mode. Selecting a validator also bypasses its all-cache-hit shortcut.

Cleanup and cache budget eviction protect file blobs and every directory-entry blob named in a retained attempt’s `inputs.json` or `result.json`. Cleanup preserves runs claimed for reset. A blob shared across attempts or runs remains reachable until its last manifest reference is gone. Deleting one hardlink leaves the others read-only, except on Windows.

### Duplicate an idle run

`RunStore.duplicate_run(run_id)` claims an idle `PENDING`, `WAITING_FOR_USER`, `SUCCESS`, `FAILED` or `CANCELED` source and returns the new run ID. It uses the same waiting-scheduler handoff as reset. Active nodes and environment builds prevent duplication. A cancellation in progress blocks a copy until the run reaches a terminal status. Schema 7 adds nullable `parent_run_id` to run summaries and state. Existing runs have null lineage. A child retains its parent ID after parent cleanup.

The child starts idle with the source status. A terminal copy records its creation time as its finish time and retains the source error. A successful copy can be reset before resume. It inherits the accepted snapshot, layout, effective inputs and sources, active node manifests, validator repair cursors and cumulative patch budget. Completed outputs reference shared blobs. Completed work directories stay with the parent. From earlier attempt archives the child retains applied patch files. The child copies unfinished work files for replay, copies the `progress.json` of unfinished nodes, leaves `items.json` and private saved items with the parent and clears provider session IDs in every inherited SDK turn. The first live child turn opens a fresh provider session and receives the replayed questions and answers. Work directory links within the node’s inputs and work directory resolve inside the child. A link outside those directories prevents publication.

Decision sequence 1 is `duplicated_from`. Current checkpoints and gates have new occurrences and retain their effective answers. Applied patch receipts retain their association with copied approvals. The child has its own event log starting at sequence 1. Drift detection compares each injected node's signatures with its signatures at duplication.

The top toolbar’s **Duplicate run** action opens the child and shows its parent ID. To change an earlier answer, reset the node that asked it in the child and resume the child. The reset plan and write acknowledgements apply as usual. The child’s manifests keep shared outputs reachable during cleanup after the source is removed.

While copying, the source row reserves `duplicating_child_id`. Files are staged under `.plynx/duplicate-<child_id>/`. A single SQLite transaction installs the child rows, renames the staged directory into `runs/` and clears the reservation. Readers discover the child at commit. Releasing or recovering an interrupted claim discards the unpublished copy.

## 9. Events and SSE

`events.jsonl`, one JSON object per line: `{ "seq": 1, "ts": 1731800000.1, "type": "node_status", "data": { … } }`. `seq` starts at 1 per run, strictly increasing, written by the run owner.

| `type` | `data` |
|---|---|
| `run_status` | `run_id`, `status`, `error?`, `title?` |
| `node_status` | `run_id`, `node_id`, `status`, `cache_hit`, `attempt`, `exit_code?`, `error?`, `warnings` |
| `node_checkpoint` | `run_id`, `node_id`, `checkpoint_id`, `occurrence_id`, `question`, `options`, `allow_freeform`, `questions` (list of `CheckpointQuestion`; `question` is a one-line summary for batch checkpoints), `graph_patch?` (`{ reason, add_nodes, rewire_inputs, retarget_stage_outputs }` for patch-confirmation checkpoints) |
| `checkpoint_resolved` | `run_id`, `node_id`, `checkpoint_id`, `occurrence_id` |
| `stage_approval` | `run_id`, `stage_id`, `title`, `occurrence_id`, `fields`, `kind` (`input`/`approval`) |
| `stage_resolved` | `run_id`, `stage_id`, `occurrence_id`, `kind` (`input`/`approval`) |
| `node_log` | `run_id`, `node_id`, `stream` (`stdout`/`stderr`/`combined`), `offset`, `lines` |
| `node_progress` | `run_id`, `node_id`, `progress` (the `progress.json` object, section 5) |

Checkpoint and stage notifications identify each request by occurrence. Resume emits each opening and resolution once per occurrence, including when reset reuses a checkpoint key or stage.

`node_log` is not stored in `events.jsonl`. The server creates it by tailing the log files and batches at most one event per 50 ms per node. When `logs/<node_id>.combined.jsonl` grows (including agent-turn summaries emitted without growing `stdout.log` or `stderr.log`), the tailer emits a `node_log` notification with `stream: "combined"` and `lines: []` so clients can advance their `after_seq` cursor against `GET .../logs/all`.

`node_progress` is not stored in `events.jsonl` either. The server sends it for each existing `progress.json` when a client connects, then each time the file changes, including the last state when the run ends. Intermediate states can be skipped. A new attempt's `node_status` is sent before its progress.

A `run_status` event with `title` updates the display title even when the status is unchanged. An explicit `null` clears the title. Events that omit `title` leave the display title as it was.

SSE (`GET /api/v1/runs/{run_id}/stream`): frames `id: <seq>`, `event: <type>`, `data: <json>`. `Last-Event-ID` resumes after that `seq`. `node_log` and `node_progress` frames have no `id`. A client opening a page first calls `GET /runs/{id}` (full state from SQLite, including `event_seq`) and `GET .../logs/...` (history), then connects the stream with `last_event_id` set to `event_seq`. The inspector uses `?follow=true` to keep receiving events after terminal states.

## 10. REST API

JSON over loopback, with no auth. Routes are mounted at `/api/v1` and root `/`.

| Method and path | Purpose |
|---|---|
| `GET /health` | `{ "status": "ok", "version": "2.5.0" }` |
| `GET /ops` | list of registered operations (`OpEntry`) |
| `GET /widgets/{pack}/{name}/{view}` | packaged widget view bundle (`WidgetAssetBundle`) for `?value_id=<id>&version=<int>` (`view` in `mini \| full`), or `404 widget_not_found` |
| `GET /workflows` | list of workflow paths with name and stage count (`WorkflowListItem`) |
| `GET /workflows/{path}` | `{ workflow, layout }` (`WorkflowDocument`) |
| `PUT /workflows/{path}` | save `{ workflow, layout }` (YAML round-trip, layout sidecar) |
| `POST /workflows/validate` | body `{ workflow }`, returns `{ issues: [{ severity, message, node_id?, port_name?, stage_id? }] }` |
| `GET /workflows/{path}/inputs` | unbound run inputs (`WorkflowInputSpec`), including optional `uri_kind` metadata |
| `GET /workflows/{path}/stage-fields` | ordered `[{ stage_id, inputs, outputs }]` (`StageFields`). Static validation errors return `422 validation_failed`. |
| `POST /workflows/stage-fields` | body `{ workflow }`, returns the same ordered descriptors for an unsaved draft |
| `GET /filesystem?kind=file\|directory&path=.&media=video/*` | list the requested server directory. `media` is optional and filters only file entries. Requires a loopback Host. Returns `{ path, parent, value, entries }`. |
| `POST /uploads` | multipart `file` up to 100 MiB. Returns `{ path }` (workspace-relative, under `.plynx/uploads/`). |
| `POST /uploads/directory` | multipart `paths` JSON array of paths relative to the selected folder's parent and repeated `files` parts in the same order. Returns `{ uri }` for the completed managed root. |
| `POST /runs` | `{ workflow_path, title?: str, workflow?: Workflow, layout?: WorkflowLayout, input_review_mode?: "missing" | "review", reviewed_stage?: str, occurrence_id?: str, inputs?: { "node.name": value }, no_cache?: bool, agent_provider?: AgentProvider, agent_model?: str, max_injected_nodes?: int }`, returns `{ run_id }` |
| `GET /runs` | list runs, newest first, `?limit=50&cursor=...&workflow_path=...`, returns `{ runs: [...], next_cursor: ..., drift_alerts?: [...] }` |
| `GET /runs/stats` | aggregated per-node execution stats & baseline drift alerts (`?workflow_path=...`), returns `{ total_runs, nodes: [...], drift_alerts: [...] }` (`RunStatsResponse`) |
| `GET /runs/{id}` | full state: run, nodes, open checkpoints (including `graph_patch` when applicable), stage gates, run inputs, ordered decisions and recorded ports (`RunState`). A node has `progress` (the `progress.json` object) while that file exists, whatever its status, and `saved_items` (`{ done, total }` from `items.json`) while that file exists; `POST /runs/{id}/reset/apply` returns both too |
| `PATCH /runs/{id}` | set or clear the title of an idle run by full ID or unique prefix. Send `{ title: string or null }`. A null or omitted title clears it. Returns `RunState` or HTTP 409 if the run is busy |
| `POST /runs/{id}/cancel` | request cancellation for a pending, running or waiting run. A terminal run or a conflicting reset, duplicate, rename or ownership handoff returns 409 `run_not_cancelable` |
| `POST /runs/{id}/duplicate` | copy an idle run by full ID or unique prefix. No request body. Returns 201 with `{ run_id, parent_run_id }` (`DuplicateRunResponse`). Missing runs return `404 run_not_found`. Ambiguous prefixes return `409 ambiguous_run_id`. Busy or ineligible sources and unavailable copy data return `409 duplication_conflict` |
| `POST /runs/{id}/reset/preview` | send `{roots?: [node_id, ...], overrides?: {"node.port": value}}` to read the reset plan in section 8. Empty selections, incompatible ports and invalid values return 422. Busy runs return 409 |
| `POST /runs/{id}/reset/apply` | repeat the preview’s `roots` and `overrides` with `plan_id` and `acknowledged_writes`. Returns `{receipt, run}` with the decision and full run state. The list must match every previewed `{node_id, op}` pair and can be omitted for an empty list. A mismatch returns 422. A stale plan or busy run returns 409 |
| `POST /runs/{id}/resume` | claim a pending, waiting, failed or canceled run and continue it, returns `{ run_id }` or HTTP 409 when busy or ineligible |
| `POST /runs/{id}/checkpoints/{node_id}/{checkpoint_id}/answer` | `{ answer: string }` for a single-question checkpoint, or `{ answers: { "<question_id>": string \| string[] } }` for a batch checkpoint, or `{ typed: record, occurrence_id: string }` for a typed checkpoint. Send exactly one answer shape and echo the checkpoint’s `occurrence_id`. Older clients can omit the ID for the first occurrence. A duplicated run requires the child occurrence ID for every checkpoint. After reset or cancellation, a reissued checkpoint requires its new occurrence ID. A submission for the previous occurrence returns 409. Invalid answers return `422 invalid_answer`. `RunState.checkpoints[]` carries `questions`, `answer`, and the decoded `answers` for batch checkpoints. |
| `POST /runs/{id}/reviews/{occurrence_id}/grants` | resolve a typed checkpoint occurrence's declared `sources` (active or archived in decision history) to short-lived, renewable, read-only capability grants (`ArtifactGrantsResponse`, optional body `{ ports?: string[] }`). Undeclared port names return `403 artifact_not_declared`; missing occurrences return `404 review_not_found`. |
| `GET /artifact-grants/{token}` | stream a granted review file artifact read-only with `HEAD` and HTTP `Range` byte-range support (`Cache-Control: private, no-store`, `Access-Control-Allow-Origin: *`). Expired tokens return `403 grant_expired`. Invalid tokens return `403 invalid_grant`. Local URI sources support a single byte range per request. |
| `GET /artifact-grants/{token}/entries/{entry_path}` | stream a single declared directory entry under a review directory grant with `HEAD` and byte-range support. Undeclared or missing entries return `404 entry_not_found`. |
| `POST /runs/{id}/stages/{stage_id}/approve` | approve the end-of-stage gate with `{ occurrence_id }` |
| `POST /runs/{id}/stages/{stage_id}/inputs` | submit deferred stage inputs (body `{ occurrence_id, inputs: { "node.name": value } }`) and resolve its `input` gate |
| `GET /runs/{id}/stream` | SSE (section 9, supports `?last_event_id=N&log_offset=N&follow=true` or `Last-Event-ID` header) |
| `GET /runs/{id}/nodes/{node_id}/logs/all?after_seq=0` | `CombinedLogsResponse` (`{ entries, next_seq, ordered }`) reading complete lines from `logs/<node_id>.combined.jsonl` (`source` in `stdout`/`stderr`/`agent`/`attempt`) with `ordered: true`. Legacy runs without `combined.jsonl` synthesize `stdout.log` then `stderr.log` with sequential `seq` and `ordered: false` (unstarted nodes with no log files return `entries: []`, `next_seq: 0`, `ordered: true`) |
| `GET /runs/{id}/nodes/{node_id}/logs/{stream}?offset=0` | `text/plain`, header `X-Next-Offset` |
| `GET /runs/{id}/nodes/{node_id}/agent-turns` | `{ schema: 1, turns: [...] }` from `nodes/<node_id>/agent_turns.json` (empty list if none) |
| `GET /filesystem?kind=file\|directory&path=.` | list a local directory. Returns its absolute `path`, absolute `parent`, selectable `value`, and `entries` with `name` and boolean `directory`. Both modes list folders. File mode also lists regular files. |
| `GET /runs/{id}/nodes/{node_id}/outputs/{name}` | fetch a file blob, a `ResultDirectoryValue` manifest, or a scalar JSON envelope. `?download=true` sends a file attachment or an on-demand uncompressed directory ZIP (`application/zip`, `ZIP_STORED`, `0o644` regular file mode). The temporary ZIP is removed after delivery. Bundles above 200 MiB total uncompressed size return `413 directory_too_large`. A missing blob returns `404 blob_not_found`. |
| `GET /runs/{id}/nodes/{node_id}/outputs/{name}/entries/{entry_path}` | fetch a single directory file by its exact decoded POSIX manifest path. Encode each URL segment separately. The server infers the media type from the filename and validates the entry digest before looking up the blob. `?download=true` sends the original bytes as an attachment under the original basename. Invalid paths, digests, or output kinds return 400. Missing entries and blobs return 404. The bundle size limit does not apply to individual entries. |
| `GET /runs/{id}/nodes/{node_id}/outputs/{name}/raw` | open the original file in a single response with `HEAD` and byte-range support. Use the URL-encoded `entry` parameter for a directory file. The UI uses this route for HTML, images, audio, video, and PDFs. HTML renders as a standalone document with an opaque origin, inline scripts and styles, and embedded images. The document can navigate its own tab. Unsupported binary formats are sent as attachments. |
| `GET /runs/{id}/nodes/{node_id}/outputs/{name}/view` | serve image, audio, video, and PDF bytes inline with byte-range support. HTML opens in a lightweight report page. Other files open in the PLynx preview UI. Omit `entry` for a standalone file. For a directory file, pass the complete manifest path in the URL-encoded `entry` query parameter. The server resolves the file again on each visit. |
| `GET /runs/{id}/nodes/{node_id}/outputs/{name}/view/report` | stream original HTML bytes for the report page's iframe, using the same optional `entry` parameter. Iframe requests receive `text/html` with a sandbox content policy. Direct requests receive `text/plain`. |
| `POST /clean` | body `{ days?: int, dry_run?: bool }`, returns `{ deleted_runs, deleted_blobs, deleted_item_folders, reclaimed_bytes }`. Abandoned saved items are deleted as in section 5. `reclaimed_bytes` is the space freed on disk by runs, saved items and blobs. Data with a remaining hardlink frees nothing |

Errors: HTTP status plus `{ "error": { "code": "snake_case", "message": "…" } }`.
Server binds `127.0.0.1` (or loopback host). CORS allows only the Vite dev origins (`http://localhost:3000`, `http://127.0.0.1:3000`) in dev mode.

The server and UI use the artifact format definitions in `plynx/server/artifacts.py`. Filename inference uses the same MIME types on every platform for supported extensions. A specific declared MIME type takes precedence. Inferred types fill in missing, invalid, or generic `text/plain` and `application/octet-stream` declarations. HTML and SVG receive their format-specific response policy when either the declaration or filename identifies them.

The output and entry endpoints support `HEAD`, which returns the same headers without the blob body. `Content-Length` is the blob's byte length, `Content-Disposition` carries the original basename, and `X-Artifact-Media-Type` carries the file's media type for preview selection. File responses set `X-Content-Type-Options: nosniff`. The output and entry endpoints serve HTML as `text/plain`. Raw SVG is served as `image/svg+xml` with a sandbox CSP that permits inline styles and embedded images. Video responses use the video media type and an inline disposition, with byte ranges available for playback. Unsupported binary types are served as attachments, as are all files requested with `download=true`. Downloads preserve file bytes.

The preview dialog allows text and HTML files up to 2,097,152 bytes and image, audio, and PDF files up to 52,428,800 bytes. These limits include the exact boundary. Directory manifests are exempt from the text limit. New tabs keep the text limit for other files and open HTML, image, audio, video, and PDF files at any size the browser can handle. Video playback depends on browser support for the file's format and codec. For HTML, the dialog builds a sandboxed frame from the fetched text. The `/view` report page streams the original file directly into a sandboxed iframe, and **View source** links to the plain-text response. On IPv6 and in browsers without Fetch Metadata headers, `/view` opens HTML in the preview UI. HTML previews use opaque origins and allow inline JavaScript, inline CSS, and embedded images. The dialog and server-rendered reports both allow WebAssembly and in-memory blob URLs for fetches and workers. The content policy blocks external resource loads and API requests. The report frames block top-level navigation.

`StageFields` carries the registry port metadata (section 3) plus `ref`, `node_id`, `label`, and `source` on each field. Authored fields have `source: "declared"`. Input descriptors retain the port’s Python `default` and `required` flag. `has_preset` distinguishes an authored `preset` from an absent literal, including when the preset is `null`. Inputs list declared fields first, then append unlisted, unbound required inputs in node declaration and Python signature order, followed by required validator inputs. Appended inputs have `source: "required"`. Outputs contain the authored list in order. These descriptions represent the workflow definition. Values from a particular run are available from the run and node APIs.

Both stage-field endpoints return structured validation failures in `error.issues` with a `stage_id` or `node_id` where available. `error.stage_fields` contains the descriptors that could be resolved. The editor uses these to show validation messages on the affected Draft cards while keeping valid fields visible.

`RunSummary` and `RunState` expose the nullable display `title`. Titles can repeat. The run ID remains the identifier for all routes. Launch and rename trim the title, treat empty text as null, and return HTTP 422 for control characters below U+0020 or a trimmed title longer than 120 characters.

For an unattended API launch, send `workflow_path` and any supplied `inputs` to `POST /runs`. Omit `input_review_mode` to use `"missing"`. For example, `{"workflow_path":"workflows/stage_example.yaml","inputs":{"join.a":"Hello","join.b":", world","end.b":"!"}}` runs both stages of the [stage example](../examples/workflows/stage_example.yaml) without an input gate.

A browser launch submits the first form with `input_review_mode: "review"`, `reviewed_stage` equal to the first stage ID, and a fresh client-generated `occurrence_id` (1–128 characters). Keep that ID when correcting errors or retrying the same form. Only first-stage editable keys are accepted in `inputs` on this request. The server validates before creating the run, records the review in the same transaction, and returns the same run ID for an identical retry or 409 for a changed request. A client can also create a review-mode run without a first-stage submission and answer the resulting gate.

On later input gates, use `stage_gates[stage_id].fields` in display order. Submit edited values keyed by `node.port`. At launch and later gates, an explicit value takes precedence over the authored preset, followed by the Python default. A required input with none of these values needs an answer. An explicit JSON `null` requires a nullable port. Empty strings, zero and false are values, except that an empty `FileUri` or `DirectoryUri` preset is not: the input gate asks for that field in both review modes and rejects an empty answer. The Browse button opens the local filesystem at the workspace. Selecting a file or directory submits its path without uploading its contents. Paths inside the workspace are relative to its root. External paths are absolute. File inputs accept an uploaded path or an existing path, and directories accept an existing directory path. File and directory path defaults resolve against the workspace like literal paths. The SDK scalar size limit applies at submission. Validation errors preserve the upload for correction and retry. The run exposes effective values in `run_inputs` and their origins in `input_sources` (`cli`, `api`, `stage`, `preset`, or `default`). Node input manifests record materialized file and directory references.

The input and approval endpoints require the occurrence ID from the open request. Resuming an ordinary wait preserves it. Resuming a canceled run opens a fresh occurrence for each pending gate. An identical retry succeeds. A conflicting or stale answer returns 409. Checkpoints retain their own answer endpoint.

For the example in section 2, `compose.inputs` contains `Suffix` (`$join.b`, default `" "`) followed by `a` (`$join.a`, required). `compose.outputs` contains `Message` (`$join.text`, `str`).

In the operation and stage forms, **Browse server** opens the workspace on the machine running PLynx. Open a directory and choose **Use this directory** to select it. **Upload from device** opens the browser's file or folder picker and transfers the chosen data to the server. With a loopback tunnel, the browser device and the server can be different machines. Folder upload requires browser support for directory selection, with at least one file. It preserves the hierarchy of the selected files and skips empty subfolders.

Folder uploads allow 1,000 files, 100 MiB per file and 1 GiB of file data in total. Paths use `/` and include a common top-level folder. Each path segment must be a portable filename. Traversal, duplicate destinations and file/directory conflicts fail the upload. PLynx stages each folder separately, discards staged files on errors or cancellation before publication, and returns one URI after publishing the entire tree. Files and folders in `.plynx/uploads/` remain until manually removed. `plynx clean` does not remove them. Clearing a field or deleting a run leaves any completed upload available to other runs.

PLynx checks submitted URI fields against the server filesystem and checks references again when preparing a node, before cache lookup. The SDK also checks the path from the executor before calling the operation. A container or executor on another machine must see the file or directory at the same absolute path. Mount a shared path where needed. Each reference stays in place even if the executor cannot access it.

## 11. CLI

| Command | Behavior |
|---|---|
| `plynx init [target_dir]` | create `.plynx/`, `workflows/.gitkeep`, `custom_packs/.gitkeep`, `plynx.yaml`, `.gitignore` entries, always write/refresh bundled `plynx-*` skills (`plynx-create-workflow`, `plynx-run-workflow`) under `.agents/skills/`, and mirror them into `.claude/skills/` only when `.claude/` or `CLAUDE.md` exists at the destination. A linked skill file is replaced atomically. A skill directory redirected outside the bundled destinations is refused |
| `plynx validate <workflow>` | static check, no code executed. Exit 0 ok (including non-blocking `warning` issues), 1 on `error` issues |
| `plynx run <workflow> [options]` | run in-process with `LocalExecutor` |
| `plynx reset <run_id> [<node>...] [--set node.port=value] [--input node.port=path] [--preview] [--plan-id <id>] [--acknowledge-write <node>] [--non-interactive] [--json]` | preview the impact of resets and edits (`--preview`, optionally `--json`). Repeat the same nodes and edits on apply. Both input flags repeat and use resume parsing. Pending edits may omit roots. Interactive runs confirm the plan and separately acknowledge writes. Non-interactive runs require `--preview` or `--plan-id <id>` (plus repeatable `--acknowledge-write <node>` for listed external writes) |
| `plynx duplicate <run_id>` | copy an idle run by full ID or unique prefix. Print the child ID on stdout and exit 0. Exit 1 if the source cannot be copied |
| `plynx resume <run_id> [options]` | continue a pending, failed, canceled, or waiting run, reusing completed node outputs |
| `plynx run-node <node_dir> [--op <op>] [--allow-side-effects]` | re-run one node attempt from `node_dir` in a scratch copy without touching SQLite (reads op from snapshot if omitted; blocks `side_effects='write'` ops unless `--allow-side-effects` is set) |
| `plynx runs [run_id] [--limit N] [--workflow PATH] [--stats] [--title TEXT] [--json]` | list recent runs (with `[DRIFT]` alerts), inspect or rename an idle run by full ID or unique prefix, or compute per-node execution & drift stats (`--stats`). The plain list with `--json` uses the `RunListResponse` shape |
| `plynx ops [OP_IDS...] [--packs] [--pack P] [--json]` | progressively discover packs (`--packs`) or registered operations filtered by `--pack` and/or `<pack>/<module>:<Name>` (or unique bare `<Name>`); `--packs` accepts pack filters. Positional IDs select operations and require omitting `--packs`. Operation tables truncate summaries to 100 characters. JSON contains full schemas for operations and summaries for packs |
| `plynx clean [--days 14] [--dry-run]` | delete old unpinned runs, saved items unused for `--days`, stale cache entries and unreferenced blobs. Reports the counts and the space freed on disk. `--dry-run` reports the same without deleting |
| `plynx ui [--port 8080] [--host 127.0.0.1] [--no-browser]` | start the server on loopback host and open the UI |
| `plynx agent-guide` | print the short overview and task index to stdout |
| `plynx agent-guide --section workflow\|pack\|run\|cache\|widgets` | print one reference section |
| `plynx agent-guide --all` | print the complete `AGENT_GUIDE.md`; mutually exclusive with `--section` |

`plynx run` options: `--title TEXT` (optional display title), `--set node.port=value` (repeatable, scalar), `--input node.port=path` (repeatable, file or directory), `--answers file.json` (`{ "node.cp_n": "value" }`, or `{ "node.cp_n": { "question_id": "value" | ["v1", "v2"] } }` for batch checkpoints, or `{"node.cp_n":{"$typed":record}}` for typed checkpoints), `--answer node.cp_n=value` (repeatable; `--answer node.cp_n.question_id=value` for a batch question, repeat it to build a `multi_select` list), `--concurrency N`, `--agent-provider <provider>`, `--agent-model <model>`, `--max-injected-nodes N`, `--non-interactive` (also when `CI=true`), `--no-cache`.

`plynx runs --title` requires a run ID and is incompatible with `--stats`. Pass an empty string to clear the title. Both title flags use the REST title validation rules. Renaming a busy run exits 1.

`plynx resume` options: `--set node.port=value` and `--input node.port=path` (persisted into `run_inputs` and resolving any waiting `input` stage gate whose fields are satisfied), `--answers file.json` and `--answer` (same forms as `plynx run`), `--approve-stage <stage_id>` (repeatable, approves a waiting `approval` stage gate), `--approve-patch <stage_id>` / `--ignore-patch <stage_id>` / `--reject-patch <stage_id>` (repeatable, answers an open validator `["Approve Patch", "Ignore", "Reject"]` checkpoint on `__stage_validator__<stage_id>`), `--concurrency N`, `--agent-provider <provider>`, `--agent-model <model>`, `--max-injected-nodes N`, `--non-interactive`. Resume validates the supplied ports against the snapshot. Partial stage inputs persist with source `cli` and keep the input gate open. Changes to completed node inputs, closed approvals, and conflicting patch decisions exit 1. The scheduler claims the run and validates snapshot edits before applying a decision to its observed occurrence.

The update notifier uses `.plynx/update_check.json` only in an existing state directory. `NO_UPDATE_NOTIFIER` or `PYTEST_CURRENT_TEST` in the environment, or `CI` equal to `1`, `true` or `yes` (case-insensitive), disables the reader and worker. The cache stores `checked_at` (UTC seconds) and `latest_version`. A missing or day-old cache triggers a detached refresh with a 1.5-second PyPI timeout. A failed fetch retains the last version and advances the timestamp. A cached update appears on stdout for `agent-guide` and on interactive stderr for `init`, `run`, `resume`, `runs` and `ui`. JSON and non-interactive run commands suppress the notice.

Exit codes of `run` and `resume`: `0` success, `1` failed, `2` blocked on a checkpoint or stage gate in non-interactive mode, `130` canceled. Interactive launches review every editable stage, including optional fields. Press Enter to keep the displayed value. Enter `:empty` for empty text, `:null` for null, or prefix a leading colon with a second colon to enter a reserved token literally. Unattended launches use missing-input mode. Resume preserves the run's review policy. Interactive checkpoints prompt in the terminal: numbered options `[1-N]`, or text when `allow_freeform`. A batch checkpoint prompts for each question in order; `multi_select` answers are comma separated.

## 12. `plynx.yaml` (optional)

```yaml
workflows: workflows                 # default: "workflows" (or list of directories: ["workflows"])
packs: [custom_packs]               # default: [], searched in order, after the packs shipped in the plynx wheel
                                     # (in the v2 repo, `builtin_packs/` is added automatically)
db: .plynx/plynx.db                  # default: ".plynx/plynx.db"
concurrency: 4                       # default: None (falls back to os.cpu_count())
env_passthrough: ["*"]               # default: inherit all; or a list of specific env var names
cache: { max_size: 10GB }            # optional LRU budget for blobs and saved items (e.g. "10GB", 10737418240)
                                     # hardlinked data counts once
agent:                               # optional coding-agent settings
  provider: default                  # AgentProvider (or PLYNX_AGENT_PROVIDER env var)
  model: ""                          # default model (or PLYNX_AGENT_MODEL env var)
  agent_concurrency: 2               # max concurrent AgentOp / StageValidatorOp attempts
  max_injected_nodes: 3              # cumulative per-run dynamic node injection budget
  models: []                         # optional autocomplete suggestions for UI <datalist>
  custom_command: ""                 # command template for AgentProvider.CUSTOM
```

Concurrency precedence: `--concurrency` > `workflow.yaml` > `plynx.yaml` > `os.cpu_count()`.
Max injected nodes precedence: `--max-injected-nodes` > `workflow.yaml` > `plynx.yaml` > `3`.
Agent `provider` / `model` precedence (resolved into `inputs.json` before `plynx-cache-1` cache-key computation): `plynx.yaml` / env -> `workflow.yaml` `agent:` -> CLI `--agent-provider` / `--agent-model` -> explicit non-default node `inputs` -> CLI `--set <node>.provider` / `--set <node>.model`.
