# PLynx v2.1.0 Remaining Implementation Checklist

Self-contained task list and exact specifications to finish **PLynx `v2.1.0`** from `main` (`c32734a`).

## 0. Rules & Baseline Context (Read First)

1. **Do not guess.** Follow the exact file paths, function names, types, CSS rules, and `data-testid` attributes below. If anything conflicts with existing code, stop and ask the user.
2. **Preserve core invariants (`AGENTS.md`, `docs/ARCHITECTURE.md`):**
   - `packages/plynx-sdk` uses Python standard library only (zero third-party dependencies).
   - `workflow.yaml` stores DAG logic only; UI coordinates stay in `.layout.json`.
   - Use `enum.StrEnum` (never magic strings) for protocol states. If `api_models.py` or `workflow/models.py` changes, run `uv run python scripts/gen_ts_types.py`.
   - Never use Tailwind `slate-*` or `emerald-*` classes; use CSS variables in `ui/src/index.css` (`docs/UI_STYLE.md`).
3. **Already implemented on `main` (do NOT redo or break):**
   - `[x]` `BUG-UI-1`: Multi-column table layout on `/workflows` and `/runs`.
   - `[x]` `FEAT-AGT-1`: `AgentOp`, `agent_turns.json`, `self.checkpoint_batch()`, and CLI harness adapters.
   - `[x]` `FEAT-AGT-3`: `self.warn()`, `StageValidatorOp` (`__stage_validator__<stage_id>`), dynamic DAG reload, baseline drift telemetry, and Stepper UI refactor (`#193`–`#197`).
   - `[x]` `FEAT-AGT-4` *(core)*: `standard_io/agent` ops and `.agents/skills/plynx-create-workflow/SKILL.md` thin shim (only Task 6 doc rule remains).
4. **Explicitly out of scope for `v2.1.0`:**
   - Do **not** implement Run Forking / Reset Nodes (`FEAT-ENG-5`) or Directory Gallery (`FEAT-UI-4`).

---

## 1. Master Checklist

- [x] **Task 1 (`BUG-UI-2`)**: Guard output previewers against binary and large files
- [x] **Task 2 (`BUG-UI-3`)**: Fix Left Dock operation card `write` badge overflow
- [x] **Task 3 (`FEAT-UI-5`)**: Add non-blocking Stepper focus dimming when `WAITING_FOR_USER`
- [x] **Task 4 (`FEAT-UI-6`)**: Add `Url` semantic port type and safe clickable HTTP(S) links
- [x] **Task 5 (`FEAT-UI-7` & `FEAT-UI-3`)**: Add port-type edge colors and connected-edge highlighting on node selection
- [ ] **Task 6 (`FEAT-AGT-4` docs & release sync)**: Add typed-output heuristic to `AGENT_GUIDE.md` and update `PROTOCOL.md`, `UI_STYLE.md`, and `CHANGELOG.md`
- [ ] **Task 7**: Pass all Python, TypeScript, UI, and wheel build checks

---

## 2. Exact Task Specifications

### Task 1 (`BUG-UI-2`): Guard Output Previewers Against Binary & Large Files

**Problem:** Unknown binary files (such as `.pptx`, `.docx`, `.xlsx`, `.zip`, `.mid`), `Directory` outputs, and huge text files currently fall through to `"text"` in `detectPreviewKind()` and run `fetch(url).then(r => r.text())`, hanging browser memory.

**What to change:**

1. **`ui/src/previewers/ArtifactPreviewDialog.tsx`**:
   - Export constants:
     - `export const MAX_TEXT_PREVIEW_BYTES = 2 * 1024 * 1024;` (2 MiB)
     - `export const MAX_MEDIA_PREVIEW_BYTES = 50 * 1024 * 1024;` (50 MiB)
   - Add `"binary"` to the return union of `detectPreviewKind(mediaType, filename)`:
     - Keep existing `"pdf"`, `"image"`, `"audio"`, `"csv"`, `"tsv"`, `"json"`, and `"markdown"` matches.
     - Return `"binary"` if `mediaType` (lowercased, before `;`) is `"application/octet-stream"`, `"audio/midi"`, `"audio/x-midi"`, `"application/zip"`, `"application/gzip"`, `"application/x-tar"`, `"application/msword"`, `"application/pdf"` is already handled above, or starts with `"application/vnd."`, `"video/"`, or `"font/"`, **or** if `filename` (lowercased) ends with any of:
       `.pptx`, `.ppt`, `.docx`, `.doc`, `.xlsx`, `.xls`, `.zip`, `.tar`, `.gz`, `.tgz`, `.bz2`, `.xz`, `.7z`, `.rar`, `.parquet`, `.feather`, `.arrow`, `.npy`, `.npz`, `.pt`, `.pth`, `.onnx`, `.safetensors`, `.pkl`, `.pickle`, `.db`, `.sqlite`, `.sqlite3`, `.bin`, `.exe`, `.dll`, `.so`, `.dylib`, `.wasm`, `.mid`, `.midi`, `.mp4`, `.mov`, `.avi`, `.mkv`, `.webm`, `.woff`, `.woff2`, `.ttf`, `.otf`.
     - Return `"text"` if `mediaType` starts with `"text/"`, equals `"application/xml"`, `"application/yaml"`, `"application/x-yaml"`, or `"application/sql"`, **or** if `filename` ends with a known text extension (`.txt`, `.log`, `.py`, `.js`, `.ts`, `.tsx`, `.jsx`, `.css`, `.html`, `.htm`, `.xml`, `.yaml`, `.yml`, `.toml`, `.ini`, `.cfg`, `.conf`, `.sh`, `.bash`, `.zsh`, `.sql`), **or** if both `mediaType` and `filename` are empty.
     - For any other unknown MIME/extension combination on a file, return `"binary"`.
   - Export helper `canPreviewArtifact(opts: { outputType?: string; kind?: string; mediaType?: string | null; filename?: string; sizeBytes?: number | null }): { previewable: boolean; reason?: string }`:
     - If `opts.outputType === "directory"` or `opts.kind === "directory"`: return `{ previewable: false, reason: "Directory output cannot be previewed inline." }`.
     - Compute `previewKind = detectPreviewKind(opts.mediaType, opts.filename)`.
     - If `previewKind === "binary"`: return `{ previewable: false, reason: "Binary file cannot be previewed." }`.
     - If `typeof opts.sizeBytes === "number"`:
       - For `"pdf" | "image" | "audio"`: if `opts.sizeBytes > MAX_MEDIA_PREVIEW_BYTES`, return `{ previewable: false, reason: "File exceeds 50 MiB preview limit." }`.
       - For all text-based kinds (`"csv" | "tsv" | "json" | "markdown" | "text"`): if `opts.sizeBytes > MAX_TEXT_PREVIEW_BYTES`, return `{ previewable: false, reason: "File exceeds 2 MiB preview limit." }`.
     - Otherwise return `{ previewable: true }`.
   - **Defense-in-depth inside `ArtifactPreviewDialog`**:
     - Pass optional `sizeBytes?: number` on `ArtifactPreviewDialogProps`. If `!canPreviewArtifact({ mediaType, filename, sizeBytes }).previewable`, do not call `fetch()`; render a neutral notice (`data-testid="preview-unavailable-notice"`) showing the `reason` and directing the user to click **Download**.
     - In the `fetch(url)` `useEffect` (used for text-based kinds), pass an `AbortController`. In `.then((res) => ...)`, inspect `res.headers.get("Content-Length")` and `res.headers.get("Content-Type")` **before** calling `res.text()`. If `Number(contentLength) > MAX_TEXT_PREVIEW_BYTES` or `detectPreviewKind(contentType, filename) === "binary"`, abort the body read and display the `preview-unavailable-notice` instead of calling `res.text()`.
2. **`packages/plynx/src/plynx/server/routes/runs.py` (`get_node_output`)**:
   - Add query parameter `download: bool = Query(default=False)`.
   - When serving a `ResultFileValue`, pass `content_disposition_type="attachment" if download else "inline"` to `FileResponse(...)` so browser `<iframe>` PDF previews render inline while explicit Download links (`?download=1` or `<a download>`) download cleanly.
3. **`ui/src/graph/NodeInspector.tsx`, `ui/src/components/StageRunContent.tsx`, and `ui/src/graph/WorkflowNode.tsx`**:
   - Extend `ArtifactPreviewTarget` (`NodeInspector.tsx`) with `sizeBytes?: number` and `outputKind?: string`, and populate `filename`, `mediaType`, `sizeBytes`, and `outputKind` in `buildOutputPreviewTarget` when `recorded?.value` (a `RecordedPort` manifest object) is available.
   - **`NodeInspector.tsx` (Outputs section)**: Check `canPreviewArtifact({ outputType: out.type, kind: target?.outputKind, mediaType: target?.mediaType, filename: target?.filename, sizeBytes: target?.sizeBytes })`. When `previewable === false`:
     - Do **not** render `<InlineOutputPreview>` (no background `fetch()`).
     - Hide the **Preview** button and render a **Download** link (`data-testid={`inspector-download-output-${out.name}`}`, `href={`${target.url}?download=1`}`, `download={target.filename}`) plus a muted `text-[11px]` reason label.
   - **`StageRunContent.tsx` (`Result`)**: Check `canPreviewArtifact({ kind: typeof kind === "string" ? kind : undefined, mediaType: media, filename, sizeBytes: typeof manifest.size_bytes === "number" ? manifest.size_bytes : undefined })`. When `previewable === false`:
     - Hide the **Preview** button (keep the **Download** link with `?download=1`).
     - Do **not** mount `<StageTextExcerpt>`, `<img>`, or `<audio>`—render `<p><code>{filename}</code></p>` (or the reason) instead.
   - **`WorkflowNode.tsx` (Output socket row)**: Only render the eye button (`data-testid={`node-output-preview-${nodeId}-${port.name}`}`) when `canPreviewArtifact(...)` (using the matching `records` entry if present and `outputType: port.type`, `mediaType: port.media`) returns `previewable === true`.
4. **Tests**:
   - Add unit tests in `ui/src/previewers/ArtifactPreviewDialog.test.tsx`, `ui/src/graph/NodeInspector.test.tsx`, and `ui/src/stepper/StepperView.test.tsx` covering `.pptx`, `.zip`, `application/octet-stream`, `Directory`, and files with `size_bytes > 2 * 1024 * 1024` (verifying `fetch` is never called and **Preview** is hidden while **Download** remains available).
   - Add route test in `tests/test_server.py` verifying `?download=1` sets `Content-Disposition: attachment` while default sets `inline`.

---

### Task 2 (`BUG-UI-3`): Fix Left Dock Operation Card `write` Badge Overflow

**Problem:** In `ui/src/index.css`, `.hub-item-node` uses `grid-template-columns: 20px 1fr 16px` (3 columns). In `ui/src/graph/OpPalette.tsx`, when `op.side_effects === "write"`, a 4th child (`palette-op-write-<id>`) is rendered inside `.hub-item-node`, breaking the 3-column grid and clipping/overflowing the card.

**What to change:**

1. **`ui/src/index.css` (`.hub-item-node`)**:
   - Change `grid-template-columns: 20px 1fr 16px;` to `grid-template-columns: 20px minmax(0, 1fr) 16px;`.
2. **`ui/src/graph/OpPalette.tsx`**:
   - Keep exactly **3 direct children** inside `button.hub-item-node`:
     1. `<FeatherIcon name="cpu" size={13} ... />`
     2. Middle column wrapper `<span className="min-w-0 flex flex-col items-start gap-0.5">`:
        - Line 1: `<span className="hub-item-node-text w-full">{op.title}</span>`
        - Line 2 (only when `op.side_effects === "write"`): keep the existing `<span data-testid={`palette-op-write-${op.id}`} ...>write</span>` badge on its own line directly underneath `op.title`.
     3. `<FeatherIcon name="help-circle" size={12} ... />`
3. **Tests**:
   - Update `ui/src/graph/OpPalette.test.tsx` to assert `.hub-item-node` has 3 direct children and `palette-op-write-<id>` renders inside the middle title container below `op.title`.

---

### Task 3 (`FEAT-UI-5`): Non-Blocking Stepper Focus Dimming on `WAITING_FOR_USER`

**Problem:** When a run pauses for human input (`WAITING_FOR_USER`), all stages look equally prominent, making it harder to spot which stage needs input.

**What to change:**

1. **`ui/src/stepper/StepperView.tsx`**:
   - Compute `const hasWaitingStage = Boolean(runState && runState.status === "WAITING_FOR_USER" && stages.some((s) => s.status === "WAITING"));`
   - For each stage in `stages.map(...)`:
     - Compute `const hasSelectedNodeInStage = Boolean(selectedNodeId && stageOfNode(workflow, selectedNodeId) === stage.id);`
     - Pass `isWaitingFocus={hasWaitingStage && stage.status === "WAITING"}` and `dimmed={hasWaitingStage && stage.status !== "WAITING" && !hasSelectedNodeInStage}` to `<StageCard>`.
2. **`ui/src/stepper/StageCard.tsx` & `ui/src/index.css`**:
   - Add optional props `dimmed?: boolean` and `isWaitingFocus?: boolean` to `StageCard`.
   - When `dimmed` is `true`, add class `stage-card-dimmed` and attribute `data-dimmed="true"` on the root `<details>` element.
   - When `isWaitingFocus` is `true`, add class `stage-card-waiting-focus` and attribute `data-waiting-focus="true"` on the root `<details>` element.
   - In `ui/src/index.css`:
     - `.stage-card-dimmed { opacity: 0.52; transition: opacity 0.15s ease-in-out; }`
     - `.stage-card-dimmed:hover, .stage-card-dimmed:focus-within { opacity: 0.92; }`
     - `.stage-card-waiting-focus { border-color: var(--color-status-in-queue); box-shadow: 0 0 0 1px rgba(255, 167, 38, 0.35); }`
     - Respect `@media (prefers-reduced-motion: reduce)` by disabling the opacity transition.
   - **Hard rule:** Do **not** add `pointer-events: none`, `inert`, `disabled`, or a modal backdrop. Users must be able to expand, inspect, preview, and download outputs from dimmed stages before answering.
3. **Tests**:
   - Add tests in `ui/src/stepper/StepperView.test.tsx` verifying:
     1. When `runState.status === "WAITING_FOR_USER"`, the waiting stage has `data-waiting-focus="true"` and completed/pending sibling stages have `data-dimmed="true"`.
     2. Clicking `<summary>` or a node/output inside a dimmed stage works normally, and selecting a node in that stage removes `data-dimmed="true"` for that stage.
     3. When `runState.status` is `"RUNNING"` or `"SUCCESS"`, no stage has `data-dimmed="true"`.

---

### Task 4 (`FEAT-UI-6`): Semantic `Url` Port Type & Safe Clickable HTTP(S) Links

**Problem:** Operations returning URLs (dashboards, pull requests, local reports) currently render as plain unclickable text.

**What to change:**

1. **SDK (`packages/plynx-sdk/src/plynx_sdk/types.py` & `__init__.py`)**:
   - In `types.py`, define:
     ```python
     Url = Annotated[str, Media("text/uri-list")]
     ```
   - Export `Url` in `types.py` (`__all__`) and `packages/plynx-sdk/src/plynx_sdk/__init__.py` (`__all__`).
   - **Important:** Do **not** add `"Url"` to `SEMANTIC_MEDIA_ALIASES` (because `SEMANTIC_MEDIA_ALIASES` is for `Path` file aliases and maps to `port_type="file"`).
2. **Static AST Extractor (`packages/plynx/src/plynx/registry/extractor.py`)**:
   - In `_parse_annotation`, handle `unwrapped.id == "Url"` (under `isinstance(unwrapped, ast.Name)`) and `unwrapped.attr == "Url"` (under `isinstance(unwrapped, ast.Attribute)`) by returning:
     ```python
     _ParsedAnnotation(port_type="str", media="text/uri-list")
     ```
   - Verify compatibility: because `port_type == "str"`, `validator.py` (`ports_compatible`) and `ui/src/graph/validation.ts` (`portsCompatible`) already allow connecting `Url` <-> `str` in both directions without changes, and `AgentOp` (`plynx_sdk/agent.py`) already treats `Annotated[str, Media("text/uri-list")]` as a `str` scalar output.
3. **Safe URL Helper (`ui/src/utils/url.ts`)**:
   - Create `ui/src/utils/url.ts` exporting `extractSafeHttpUrl(raw: unknown): string | null`:
     - Must accept only `typeof raw === "string"`. Trim leading/trailing whitespace.
     - Return `null` if empty or if internal whitespace exists (`/\s/.test(trimmed)`).
     - Parse with `new URL(trimmed)`. Return `parsed.href` **only** when `parsed.protocol === "http:" || parsed.protocol === "https:"`.
     - Return `null` for all other schemes (`javascript:`, `data:`, `vbscript:`, `file:`, `mailto:`, relative strings).
4. **UI Rendering (`FeatherIcon.tsx`, `StageRunContent.tsx`, `NodeInspector.tsx`, `TextPreviewer.tsx`)**:
   - **`ui/src/components/FeatherIcon.tsx`**: In `getPortIconName(portType, media)`, if `media === "text/uri-list"`, return `"external-link"`.
   - **`ui/src/components/StageRunContent.tsx` (`Result`)**: When `kind === "scalar"` and `extractSafeHttpUrl(manifest.value)` returns `safeHref`, render:
     ```tsx
     <a
       href={safeHref}
       target="_blank"
       rel="noopener noreferrer"
       data-testid={`stage-output-link-${refName}`}
       className="inline-flex items-center gap-1 break-all underline text-[var(--color-primary)]"
     >
       <span>{String(manifest.value).trim()}</span>
       <FeatherIcon name="external-link" size={12} />
     </a>
     ```
   - **`ui/src/previewers/TextPreviewer.tsx`**:
     - Safely auto-linkify `http://` and `https://` URLs inside rendered text using React elements (split lines/tokens and validate each candidate URL with `extractSafeHttpUrl`; **never** use `dangerouslySetInnerHTML`). Every rendered `<a>` must have `target="_blank"` and `rel="noopener noreferrer"`.
     - Because `NodeInspector.tsx` (`InlineOutputPreview`) and `ArtifactPreviewDialog.tsx` render unwrapped scalar string outputs through `<TextPreviewer>`, both views automatically gain safe clickable links.
5. **Tests**:
   - Add extractor tests in `tests/test_extractor.py` for `Url`, `Url | None`, and `plynx_sdk.Url` (both input and output ports -> `type == "str"`, `media == "text/uri-list"`), plus wiring `Url -> str` and `str -> Url` in `tests/test_validator.py` (or existing validator test file).
   - Add unit tests in `ui/src/utils/url.test.ts` and UI component tests verifying `https://example.com/pr/1` renders `<a target="_blank" rel="noopener noreferrer">` while `javascript:alert(1)` and `data:text/html,...` render as plain non-clickable text.

---

### Task 5 (`FEAT-UI-7` & `FEAT-UI-3`): Type-Colored Graph Edges & Connected-Edge Selection Highlighting

**Problem:** All Graph edges currently share a flat `#777777` (or green/red run status) color, making port data types and connected paths hard to trace in dense DAGs.

**What to change:**

1. **Port Color Helper (`ui/src/components/FeatherIcon.tsx`)**:
   - Update signature to `export function getPortIconColor(portType: string, media?: string | null): string` (keeping the 1-arg call backward-compatible):
     - If `media === "text/uri-list"`: return `"#14b8a6"` (teal).
     - Keep all existing type colors unchanged: `str` `#38c172`, `int`/`float` `#00d8ff`, `bool` `#ffa726`, `json`/`dict`/`list` `#d946ef`, `file` `#2680eb`, `directory` `#ecc94b`, default `#b0b0b0`.
   - Pass `port.media` to `getPortIconColor(port.type, port.media)` in `WorkflowNode.tsx` and `NodeInspector.tsx` so socket dots, inspector icons, and edges match 100%.
2. **Base Edge Styling (`ui/src/graph/layout.ts` & `ui/src/index.css`)**:
   - In `buildGraphElements` (`ui/src/graph/layout.ts` around line 776):
     - Resolve the source output port spec (`srcPort`) from `resolveNodePorts(ref.from_node, nodesDef[ref.from_node], workflow, opsMap[nodesDef[ref.from_node].op]).outputs.find((o) => o.name === ref.output)` (falling back to target input port spec if missing).
     - Compute `const portType = srcPort?.type ?? "str";` and `const portMedia = srcPort?.media ?? null;` and `const typeColor = getPortIconColor(portType, portMedia);`.
     - Compute base `stroke`, `strokeWidth`, `strokeOpacity`, and `strokeDasharray`:
       - **Editor mode (`!runState`)**:
         - `stroke = typeColor`, `strokeWidth = 3`, `strokeOpacity = 0.75`.
       - **Run Inspection mode (`Boolean(runState)`)**:
         - If `sourceState?.status === "FAILED"`: `stroke = "#f44336"`, `strokeWidth = 3.5`, `strokeOpacity = 0.9` (failure red overrides type color).
         - Else if `isRunning`: `stroke = typeColor`, `strokeWidth = 3.5`, `strokeOpacity = 0.95`, `animated = true`.
         - Else if `sourceState?.status === "SUCCESS"`: `stroke = typeColor`, `strokeWidth = 3`, `strokeOpacity = 0.85`.
         - Else (`PENDING`, `BLOCKED`, `CANCELED`, `WAITING_FOR_USER`, or not in run): `stroke = typeColor`, `strokeWidth = 2.5`, `strokeOpacity = 0.3`, plus `strokeDasharray = "6 4"` when `sourceState?.status === "CANCELED" || sourceState?.status === "BLOCKED"`.
     - Include `portType`, `portMedia`, and `typeColor` in `edge.data`.
   - In `ui/src/index.css` (`.react-flow__edge .react-flow__edge-path`):
     - Remove any CSS rule that blocks inline `stroke` or `strokeOpacity` from taking effect; keep `.react-flow__edge.selected .react-flow__edge-path` highlight support.
3. **Selection Precedence (`ui/src/graph/GraphView.tsx` `renderedEdges`)**:
   - Apply this exact 3-way precedence in `renderedEdges`:
     1. **Edge selected (`Boolean(selectedEdgeId)`)**:
        - Matching edge (`edge.id === selectedEdgeId`): `selected: true`, `zIndex: 20`, `className: "is-selected-edge"`, `style: { ...edge.style, stroke: "#2680eb", strokeWidth: 5, strokeOpacity: 1 }`.
        - Non-matching edges: `className: "is-dimmed-edge"`, `style: { ...edge.style, strokeOpacity: 0.22 }`.
     2. **Operation node selected (`Boolean(selectedNodeId) && !isStageGroupId(selectedNodeId) && !isStageValidatorNodeId(selectedNodeId)`)**:
        - Connected edge (`edge.source === selectedNodeId || edge.target === selectedNodeId`):
          - Keep `edge.style?.stroke` (its type/status color), set `zIndex: 15`, `className: "is-connected-edge"`, `style: { ...edge.style, strokeWidth: 4.5, strokeOpacity: 1 }`.
        - Unconnected edge (`edge.source !== selectedNodeId && edge.target !== selectedNodeId`):
          - Set `className: "is-dimmed-edge"`, `style: { ...edge.style, strokeWidth: 2, strokeOpacity: 0.18 }`.
     3. **No node or edge selected (or stage group / stage validator selected)**:
        - Return `built.edges` unchanged.
4. **Tests**:
   - Add unit tests in `ui/src/graph/layout.test.ts` verifying edges get `getPortIconColor(portType, portMedia)` in Editor and Run modes (and `#f44336` when upstream `FAILED`).
   - Add component tests in `ui/src/graph/GraphView.test.tsx` verifying that selecting node `B` marks incoming/outgoing edges of `B` with `is-connected-edge` (`strokeOpacity: 1`, `strokeWidth: 4.5`) and unrelated edges with `is-dimmed-edge` (`strokeOpacity: 0.18`), in both Editor and `RunInspector` modes.

---

### Task 6 (`FEAT-AGT-4` Docs & Release Sync): Update Guides, Protocol, Style Doc, and Changelog

1. **`docs/AGENT_GUIDE.md` & `packages/plynx/src/plynx/skills/plynx-create-workflow/SKILL.md`**:
   - In `docs/AGENT_GUIDE.md` Section 3 (*Workflow Design & Granularity Heuristics*), add heuristic **7. Typed Previewable Outputs Over Opaque Directories / Paths**:
     - Instruct agents to declare explicit previewable output types (`ImageFile`, `MarkdownFile`, `CsvFile`, `PdfFile`, `AudioWav`, `JsonFile`, `TextFile`, `Url`) in `class Outputs(TypedDict)` instead of writing files into a folder and returning a `Directory` or raw path `str`, so operators can inspect outputs inline in Stepper and `.PropertiesBar`. Reserve `Directory` strictly for dynamic `N`-file collections.
   - Mention `Url` (`Annotated[str, Media("text/uri-list")]`) in `docs/AGENT_GUIDE.md` Section 7 and add a concise 1-clause reminder about typed previewable outputs in `SKILL.md` Step 3.
2. **`docs/PROTOCOL.md` & `docs/UI_STYLE.md`**:
   - Document `Url` in `docs/PROTOCOL.md` alongside semantic media aliases (`port_type: "str"`, `media: "text/uri-list"`).
   - Document port-type edge colors, connected-edge node selection highlighting, non-blocking Stepper `WAITING_FOR_USER` dimming, and binary/size preview guards in `docs/UI_STYLE.md`.
3. **`CHANGELOG.md`**:
   - Add concise entries under `## [Unreleased]` for Tasks 1–5.

---

## 3. Verification Suite (Must All Pass Before Finishing)

Run from `/home/khaxis/workspace/plynx`:

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
uv run python scripts/gen_ts_types.py --check

cd ui && npm run lint && npm run typecheck && npm test && npm run build && cd ..

uv run python scripts/build.py
uv run pytest tests/test_wheel.py
```
