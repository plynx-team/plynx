# PLynx UI QoL, Stepper/Graph Density & Stage-Curation Plan

Self-contained implementation plan for **PLynx** on branch `feat/ui-qol-improvements` (`main` baseline: `11feb31`, post-`v2.1.0` PR #200). Execute all commands from the `/home/khaxis/workspace/plynx` repository root unless noted.

---

## 0. Rules, Hard Guardrails & Explicit Non-Goals (Read First)

1. **Follow `AGENTS.md`, `docs/UI_STYLE.md`, `docs/ARCHITECTURE.md`, and `docs/PROTOCOL.md`.** If any requirement conflicts with an invariant, stop and ask the owner—do not guess.
2. **Strict Scope Lock (Do NOT implement anything outside this plan):**
   - **No new runtime dependencies** in `packages/plynx-sdk` (stdlib only), `packages/plynx`, or `ui/package.json` (do **not** install third-party split-pane or modal libraries; use lightweight React pointer events + CSS).
   - **No REST API, SQLite schema, or `workflow.yaml` schema changes.** `stages.<id>.inputs` and `stages.<id>.outputs` already exist in `workflow.yaml` and `ui/src/api/types.gen.ts`. If `api_models.py` or `workflow/models.py` is touched for any reason, run `uv run python scripts/gen_ts_types.py`.
   - **Do NOT implement out-of-scope backlog items:** no `Directory` gallery previewer (`FEAT-UI-4`), no Run Forking (`FEAT-ENG-5`), no Run Aliases (`FEAT-ENG-6`), no Cross-Run Checkpoint Memory (`FEAT-ENG-1`), and no custom JS frontend extensions (`FEAT-UI-1`).
3. **Preserve Accessibility & E2E Contracts (`ui/e2e/smoke.spec.ts`):**
   - Keep existing `data-testid` attributes (`artifact-preview-dialog`, `run-inputs-modal`, `logs-panel`, `stage-card-<id>`, `node-inspector`, `stage-inspector`, etc.).
   - Keep `aria-label={`Preview ${label}`}` (calling `event.currentTarget.focus()` before `onPreviewArtifact` so focus returns on modal close), `aria-label={`Download ${label}`}`, `aria-label="Close dialog"`, and `aria-label={`Upload file for ${port.name}`}` on file `<input type="file">` controls.
   - Keep `StepperView`'s narrow-pane inline inspector fallback (`contentRect.width < 760` rendering `.PropertiesBar` inside `<details>` of `StageCard`); disable horizontal drag-resizing when `.PropertiesBar` is rendered inline.
4. **Theme & Icon Invariants (`docs/UI_STYLE.md`):**
   - Use CSS custom properties in `ui/src/index.css` (`--bg-app`, `--bg-panel`, `--bg-panel-secondary`, `--border-subtle`, `--text-primary`, `--text-secondary`, `--text-tertiary`, `--color-primary`). Never use Tailwind `slate-*` or `emerald-*`.
   - Render all icons via `<FeatherIcon name="..." />`.

---

## 1. Master Phased Checklist

### Phase 1 — Resizable Panes & Modal Ergonomics (`FEAT-UI-8`, `FEAT-UI-10`, `FEAT-UI-11`)
- [x] **P1.1**: Shared pointer-sash resize hook/utility with viewport clamping, `localStorage` persistence, and double-click reset
- [x] **P1.2**: Resizable docked `.PropertiesBar` (`NodeInspector`, `StageInspectorPanel`, `RunInspector`) + responsive `@container` `.ParameterItem` column sizing
- [x] **P1.3**: Resizable bottom `LogsPanel` drawer height (`stdout` / `stderr` / `Agent Turns`)
- [x] **P1.4**: Safe backdrop-click (`pointerdown`-guarded) + `Escape` dismissal with dirty-form guards across all modals
- [x] **P1.5**: Drag-resizable & 1-click Maximizable/Restorable modal frame (`ArtifactPreviewDialog` & `RunInputsForm` modal)

### Phase 2 — Stepper/Stage Density, Boxed Outputs & Sidebar Preview Caps (`FEAT-UI-9`, `FEAT-UI-12` Part A)
- [x] **P2.1**: Frontier-only Stage auto-open in Run mode (`StageCard` + `StepperView`) with `manuallyToggled` preservation & collapsed output-count badge
- [x] **P2.2**: Distinct `.stage-field` Label vs. Value visual hierarchy, tighter vertical spacing, and `22rem` `@container` breakpoint
- [x] **P2.3**: Recessed output value boxes for multi-line/file artifacts, inline single-line scalars, and compact `22px` header/inline `Preview` & `Download` actions
- [x] **P2.4**: Compact single-row drag-target file input (`PortInput`) & collapsible `Optional inputs (N)` / muted default receipts in Stage forms (`StageInputForm`, `SubmittedStageInputs`)
- [x] **P2.5**: Bounded inline output preview cutoff (`400` chars / `8` lines, HTTP `Range` fetch) + `"Preview full output"` action in `NodeInspector` (`FEAT-UI-9`)

### Phase 3 — Graph Default Collapsing, 2-Tier Inspector & 1-Click `★` Stage Pinning (`FEAT-UI-12` Part B)
- [x] **P3.1**: Safe `stages.<id>.inputs` / `outputs` mutation helpers & automatic stale-ref cleanup in `ui/src/graph/mutations.ts`
- [x] **P3.2**: 2-tier port ordering (Primary vs. muted Optional Defaults) + 1-click `★` "Expose in Stage" toggle in `NodeInspector` & exposed-fields list in `StageInspectorPanel`
- [x] **P3.3**: Collapse untouched optional-default widgets on Graph `WorkflowNode` cards behind a `+ N defaults` toggle

### Phase 4 — Agent Stage-Curation Guidance & `plynx validate` Lint (`FEAT-AGT-7`)
- [x] **P4.1**: Non-blocking `plynx validate` stage field hygiene warnings (`> 6` stage inputs, `> 3` stage outputs, `> 40`-char / multiline labels)
- [x] **P4.2**: Concise port naming, stage curation (`1–4` inputs, `1–2` outputs, `<= 28`-char labels), and single-output `RepeatText` update in `docs/AGENT_GUIDE.md`

### Phase 5 — Docs Sync, Test Suites & Full Packaging Gate
- [ ] **P5.1**: Update `docs/UI_STYLE.md`, `docs/PROTOCOL.md`, and `CHANGELOG.md` (`## [Unreleased]`)
- [ ] **P5.2**: Add/update Vitest unit tests, pytest validator/doc tests, and Playwright E2E assertions (`ui/e2e/smoke.spec.ts`)
- [ ] **P5.3**: Pass full Python + UI + Wheel verification suite cleanly

---

## 2. Detailed Phase Specifications

### Phase 1 — Resizable Panes & Modal Ergonomics (`FEAT-UI-8`, `FEAT-UI-10`, `FEAT-UI-11`)

*(Disjoint from Python backend; owns `ui/src/utils/resizable.ts` [new], `LogsPanel.tsx`, modal wrappers, and layout sash CSS in `ui/src/index.css`.)*

#### P1.1 & P1.2: Resizable `.PropertiesBar` + Responsive Field Grid (`FEAT-UI-8`)
- **Problem**: `.PropertiesBar` (`ui/src/index.css` line 1322) is hardcoded to `width: 300px; min-width: 300px`, truncating snake_case port names (`38%` = `~105px`), while naive percentage columns (`grid-template-columns: 38% 1fr` on `.ParameterItem`, line 1447) waste horizontal space if widened.
- **What to build**:
  - [x] Create a small zero-dependency hook/component (e.g. `ui/src/utils/useResizableSize.ts`) managing pointer-drag resizing (`setPointerCapture` / `pointermove` / `pointerup`), safe `localStorage` read/write (swallowing storage errors in private/sandboxed browsers), viewport clamping on window resize, and double-click reset.
  - [x] Apply shared width state (`localStorage` key `plynx:ui:propertiesWidth`, default `340`, min `280`, max `Math.min(720, Math.floor(window.innerWidth * 0.45))`) across all docked `.PropertiesBar` surfaces:
    1. `ui/src/graph/NodeInspector.tsx` (both `<aside className="PropertiesBar">` branches — skip sash & fixed pixel width when rendered inside `.stepper-workspace details .PropertiesBar`, or pass an `inline?: boolean` prop from `StepperView.tsx`).
    2. `ui/src/graph/StageInspectorPanel.tsx`.
    3. `ui/src/components/RunInspector.tsx` (Graph mode `<aside className="PropertiesBar" aria-label="Stage properties">`).
  - [x] Render a `4px`-wide left-edge drag sash (`role="separator"`, `aria-orientation="vertical"`, `aria-label="Resize properties pane"`, `data-testid="properties-resize-handle"`, `cursor: col-resize`) that highlights `var(--color-primary)` on `:hover` / active drag and resets width to `340px` on `onDoubleClick`.
  - [x] Enforce `min-width: 360px` on the center Graph/Stepper flex column (`WorkflowEditor.tsx` & `RunInspector.tsx`) so `.PropertiesBar` can never crush the main workspace.
  - [x] Update `ui/src/index.css`:
    - Add `container: properties-bar / inline-size;` on `.PropertiesBar`.
    - Change `.ParameterItem` from `grid-template-columns: 38% 1fr` to `grid-template-columns: minmax(96px, 140px) minmax(0, 1fr)` so widening `.PropertiesBar` gives 100% of extra width to inputs/previews.
    - Add `@container properties-bar (width < 290px)` stacking `.ParameterItem` to `grid-template-columns: minmax(0, 1fr)`.

#### P1.3: Resizable `LogsPanel` Drawer (`FEAT-UI-8`)
- **Problem**: `ui/src/components/LogsPanel.tsx` (line 375) hardcodes log body height to `h-48` (`192px`).
- **What to build**:
  - [x] Add a `4px`-tall top-edge drag sash on `LogsPanel` (`role="separator"`, `aria-orientation="horizontal"`, `aria-label="Resize logs panel"`, `data-testid="logs-resize-handle"`, `cursor: row-resize`, hidden when `collapsed === true`).
  - [x] Persist height under `localStorage` key `plynx:ui:logsHeight` (default `192`, min `96`, max `Math.floor(window.innerHeight * 0.6)`); double-clicking the sash resets height to `192px`. If dragging while `collapsed` is false, apply `style={{ height: `${logsHeight}px` }}` in place of hardcoded `h-48`.

#### P1.4: Safe Backdrop Dismissal, `Escape` & Dirty-Form Guards (`FEAT-UI-10`)
- **Problem**:
  - `ArtifactPreviewDialog.tsx` (`<dialog>`) ignores backdrop clicks.
  - `RunInputsForm.tsx` (`asModal={true}`) ignores both backdrop clicks and `Escape`.
  - `NewWorkflowModal.tsx` and `WorkflowEditorModals.tsx` (`modal-add-stage`) close unconditionally on backdrop click even when the user has typed unsaved form input, and naive `onClick` on backdrops can misfire when dragging text selections or resize handles out of a modal.
- **What to build**:
  - [x] **Pointer-down origin guard**: Only treat a backdrop click as an outside dismissal when **both** `pointerdown` and `click` originated on the backdrop itself (never when dragging a text selection or resize handle from inside the dialog and releasing outside).
  - [x] **`ArtifactPreviewDialog.tsx`** (read-only): Dismiss via `onClose()` on `Escape` (existing `onCancel`) and on `pointerdown`-verified backdrop clicks outside `.PreviewDialogWindow` (`data-testid="artifact-preview-window"`).
  - [x] **`RunInputsForm.tsx` (`asModal={true}`)**: Determine `isDirty` from whether any `StageInputForm` draft field was modified (`onDirtyChange?: (dirty: boolean) => void` from `StageInputForm`) or `noCache === true`. Allow `Escape` and `pointerdown`-verified backdrop clicks to call `onClose()` **only when `!isDirty && !busy`**; explicit `Cancel` and `X` buttons always close.
  - [x] **`NewWorkflowModal.tsx`**: Compute `isDirty = Boolean(name.trim() || description.trim() || pathManuallyEdited)`. Block backdrop-click and `Escape` dismissal when `isDirty || isSubmitting` (keep explicit `Cancel` and `X` buttons active).
  - [x] **`WorkflowEditorModals.tsx`**:
    - `unsaved-run-confirm-dialog` & `modal-delete-stage`: Add `Escape` key dismissal + `pointerdown`-guarded backdrop click.
    - `modal-add-stage`: Compute `isDirty = Boolean(newStageModalTitle.trim() || newStageModalRequireApproval)`; allow backdrop/`Escape` dismissal only when `!isDirty` (explicit `Cancel` always closes).

#### P1.5: Resizable & Maximizable Modals (`FEAT-UI-11`)
- **Problem**: `ArtifactPreviewDialog` (`max-width: 56rem; max-h-[90vh]`) and `RunInputsForm` (`asModal`, `max-w-2xl max-h-[90vh]`) have fixed max dimensions that cramp wide CSV tables, Markdown reports, PDFs, or multi-field launch forms.
- **What to build**:
  - [x] Add a reusable modal frame behavior (shared component or hook, `localStorage` keys `plynx:ui:previewModalBounds` and `plynx:ui:runModalBounds`) to `ArtifactPreviewDialog` and `RunInputsForm` (`asModal`):
    1. **Header Maximize / Restore button**: Next to the `X` close button, add `<button type="button" aria-label={maximized ? "Restore dialog size" : "Maximize dialog"} data-testid="btn-toggle-maximize-modal">` with `<FeatherIcon name={maximized ? "minimize-2" : "maximize-2"} size={14} />`. When maximized, size the window to `calc(100vw - 2rem)` by `calc(100vh - 2rem)`.
    2. **Edge/corner drag resize**: Add right, bottom, and bottom-right resize handles (`data-testid="modal-resize-handle-se"`, disabled while `maximized`), clamping width to `[420px, window.innerWidth - 32]` and height to `[280px, window.innerHeight - 32]`, keeping `.preview-content-box` / modal body `flex-1 min-h-0 overflow-auto` so internal scrolling never breaks.

---

### Phase 2 — Stepper/Stage Density, Boxed Outputs & Sidebar Preview Caps (`FEAT-UI-9`, `FEAT-UI-12` Part A)

*(Owns `StepperView.tsx`, `StageCard.tsx`, `StageRunContent.tsx`, `SubmittedStageInputs.tsx`, `StageTextExcerpt.tsx`, `StageInputForm.tsx`, `PortInput.tsx`, `NodeInspector.tsx` `InlineOutputPreview`, and `.stage-field*` CSS.)*

#### P2.1: Frontier-Only Stage Auto-Open (`StageCard.tsx` & `StepperView.tsx`)
- **Problem**: `StageCard.tsx` (lines 40–49) sets `open = true` whenever `hasReadyOutput === true`, leaving every completed stage wide open in multi-stage runs.
- **What to build**:
  - [x] In `StepperView.tsx`, compute `frontierStageId` when `Boolean(runState)`:
    1. First stage with `stage.status === "WAITING"` or `stage.actions.length > 0`, else
    2. First stage with `stage.status === "FAILED"`, else
    3. First stage with `stage.status === "RUNNING"`, else
    4. Last stage in `stages` that has `stage.completed > 0` or produced outputs (falling back to `stages.at(-1)?.id`).
  - [x] Pass `isFrontier={!runState || stages.length === 1 || stage.id === frontierStageId}` and `readyOutputCount` (number of produced featured outputs, or `1` if fallback produced output exists) to `StageCard`.
  - [x] In `StageCard.tsx`:
    - Initialize `open` to `Boolean(isFrontier || attention || hasDraftErrors || showInline)`.
    - When `isFrontier` or `attention` changes during a live run: if `!manuallyToggled.current && !showInline`, set `setOpen(Boolean(isFrontier || attention || hasDraftErrors))`. Thus when Stage 1 completes and Stage 2 becomes `isFrontier`, Stage 1 auto-collapses and Stage 2 auto-opens—**never** closing a stage where `manuallyToggled.current === true`!
    - In `StageStatus` (`StageCard.tsx` line 8), when `readyOutputCount > 0`, append a muted summary item (`{readyOutputCount} {readyOutputCount === 1 ? "output" : "outputs"}`) so collapsed completed stages clearly advertise available outputs in 1 line.

#### P2.2 & P2.3: `.stage-field` Hierarchy, Boxed Outputs & Compact Actions (`index.css`, `StageRunContent.tsx`, `SubmittedStageInputs.tsx`)
- **Problem**: Labels and values share primary white text with no dividers or value boxes, `.stage-fields` collapses to 1 column at `< 32rem` (`512px`), and each output renders raw unboxed text plus a second row of tall `32px` buttons.
- **What to build**:
  - [x] Update `.stage-fields` / `.stage-field` / `.stage-field-label` in `ui/src/index.css`:
    - Tighten StageCard body spacing (`space-y-3 p-2.5` instead of `space-y-4 p-3`) and `StageRunContent` spacing (`space-y-3` instead of `space-y-4`, `stage-fields` with subtle row dividers `divide-y divide-[var(--border-subtle)]`).
    - `.stage-field`: `grid-template-columns: minmax(7rem, min(30%, 11rem)) minmax(0, 1fr); gap: 0.25rem 0.75rem; padding: 0.375rem 0; font-size: var(--font-size-sm);`.
    - `.stage-field-label`: `color: var(--text-secondary); font-size: var(--font-size-sm); font-weight: var(--font-weight-semibold); line-height: 1.4;`.
    - Lower `@container stage-fields` single-column stack threshold from `(width < 32rem)` to `(width < 22rem)` (`352px`).
  - [x] Update `Result` in `ui/src/components/StageRunContent.tsx`:
    - **Short single-line scalars & single HTTP(S) URLs** (`kind === "scalar"`, `!String(scalarValue).includes("\n")`, `String(scalarValue).length <= 120`): render inline on the value row (`text-[var(--text-primary)]`, monospace for numbers/booleans) alongside compact right-aligned action buttons—no full-width block box.
    - **Multi-line scalars, text/Markdown/JSON/CSV excerpts (`StageTextExcerpt`), and non-previewable filenames**: wrap inside a recessed output box (`rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-2.5 py-1.5 text-xs max-h-24 overflow-hidden`).
    - **Compact `22px` action buttons**: Replace full `32px` `.control-button` rows below outputs with compact `h-[22px] min-h-[22px] px-2 text-[11px]` `.control-button` controls tucked into a compact header/inline action cluster—**preserving** `aria-label={`Preview ${label}`}` (and `event.currentTarget.focus()`) and `aria-label={`Download ${label}`}`!
  - [x] Update `ui/src/components/SubmittedStageInputs.tsx`:
    - Style `source === "default"` rows with muted value text (`text-[var(--text-secondary)]`) and a subtle `default` pill.
    - Clamp multi-line or `> 160`-char submitted string/JSON values to `max-h-16 overflow-y-auto rounded bg-[var(--bg-panel-secondary)] border border-[var(--border-subtle)] px-2 py-1 font-mono text-[11px]` instead of unbounded raw `whitespace-pre-wrap`.

#### P2.4: Compact Stage File Input & Collapsible Optional Stage Inputs (`PortInput.tsx`, `StageInputForm.tsx`)
- **Problem**: `PortInput.tsx` (`fileDropZone`, lines 559–646) renders both a tall dashed box and a second path `<input>` (~95px per file port), and `StageInputForm` shows all optional defaulted stage inputs at equal prominence with required inputs.
- **What to build**:
  - [x] In `ui/src/components/PortInput.tsx` (`fileDropZone && port.type === "file"`):
    - Replace the stacked dashed box + path input with a single compact drag-target row (`stage-file-picker flex items-center gap-1.5 rounded border p-1`, highlighting border in `var(--color-primary)` on `dragover`) containing:
      1. The path/status `<input id={id} data-testid={effectiveTestId} type="text" ... />` (`flex-1 min-w-0 px-2 py-1 text-xs font-mono`, showing `"Uploaded: <name>"` hint or path), and
      2. A compact `<label className="control-button !h-6 !min-h-6 !px-2 !text-[11px] shrink-0">` upload button wrapping `<input type="file" aria-label={`Upload file for ${port.name}`} ... className="sr-only" />` (**keep exact `aria-label={`Upload file for ${port.name}`}` for E2E compatibility!**).
  - [x] In `ui/src/components/StageInputForm.tsx`:
    - Expose `onDirtyChange?: (dirty: boolean) => void` (true when `Object.keys(draft).length > 0`) for `RunInputsForm` modal guard.
    - Partition `fields` into **Primary** (`field.required` or `key in existing` with non-default override or `Boolean(errors[key])` or when *all* fields in the stage are optional and `fields.length <= 3`) vs. **Optional Defaults** (`!field.required` when the stage already has `>= 1` Primary field and `fields.length > 3`).
    - Render Primary fields immediately; wrap Optional Defaults in a `<details data-testid="stage-optional-inputs">` (`<summary className="cursor-pointer text-xs text-[var(--text-secondary)]">Optional inputs ({optionalControls.length})</summary>`) auto-opened if any optional field has a draft edit or validation error.

#### P2.5: Properties Pane Inline Output Preview Cutoff (`NodeInspector.tsx`, `FEAT-UI-9`)
- **Problem**: `InlineOutputPreview` (`ui/src/graph/NodeInspector.tsx` lines 149–275) fetches up to `2 MiB` per output and mounts full Markdown/JSON/CSV/Text previewers in `max-h-40` blocks for every produced output.
- **What to build**:
  - [x] Export constants `INLINE_PREVIEW_MAX_BYTES = 2048`, `INLINE_PREVIEW_MAX_CHARS = 400`, and `INLINE_PREVIEW_MAX_LINES = 8`.
  - [x] For non-media (`!isDirectUrl`) text/JSON/Markdown/CSV outputs in `InlineOutputPreview`, send `headers: { Range: `bytes=0-${INLINE_PREVIEW_MAX_BYTES - 1}` }` (falling back safely if a mock/server returns `200` within `MAX_TEXT_PREVIEW_BYTES`, slicing to `INLINE_PREVIEW_MAX_BYTES` if larger).
  - [x] Truncate `displayContent` when `response.status === 206`, `(target.sizeBytes ?? 0) > INLINE_PREVIEW_MAX_BYTES`, `displayContent.length > INLINE_PREVIEW_MAX_CHARS`, or line count `> INLINE_PREVIEW_MAX_LINES`.
  - [x] Pass `onPreviewArtifact` into `InlineOutputPreview`:
    - If short and untruncated (`isScalarPrimitive && !displayContent.includes("\n") && displayContent.length <= 100`), render a compact 1-line recessed value (`py-1 px-2 font-mono text-xs`).
    - Otherwise render the capped excerpt (`max-h-28 overflow-hidden`) and, when `isTruncated && onPreviewArtifact`, render a compact footer bar with `<button type="button" data-testid={`inline-preview-expand-${target.title}`} onClick={...}>Preview full output</button>` opening `ArtifactPreviewDialog`.

---

### Phase 3 — Graph Default Collapsing, 2-Tier Inspector & 1-Click `★` Stage Pinning (`FEAT-UI-12` Part B)

*(Owns `ui/src/graph/mutations.ts`, `WorkflowNode.tsx`, `NodeInspector.tsx` port sections, `StageInspectorPanel.tsx`, and `WorkflowEditor.tsx` wiring.)*

#### P3.1: Safe Stage Field Mutations & Stale-Ref Hygiene (`ui/src/graph/mutations.ts`)
- **Problem**: `validator.py` (lines 156–177) raises validation errors if a `stages.<id>.inputs` entry points to a deleted node, a node in another stage, or a port present in `node.inputs` (`"input is already wired/fixed in YAML"`). Currently `mutations.ts` does not manage `stages.<id>.inputs` / `outputs`.
- **What to build**:
  - [x] Add `toggleStagePortInWorkflow(workflow: Workflow, nodeId: string, portName: string, direction: "input" | "output", defaultLabel?: string): Workflow` in `ui/src/graph/mutations.ts`:
    - Resolve `node = workflow.nodes?.[nodeId]` and `stageId = node.stage || DEFAULT_STAGE_ID`; return `workflow` unchanged if missing.
    - Ref string is `ref = `$${nodeId}.${portName}`` (note: raw in-memory `Workflow` model stores single `$`; `prepareWorkflowForSave` only escapes `$$` inside `node.inputs`, **never** inside `stage.inputs[i].ref`—verify `prepareWorkflowForSave` leaves `stage.inputs` / `stage.outputs` `ref` untouched!).
    - **Input toggle (`direction === "input"`)**:
      - If `extractNodeRef(node.inputs?.[portName]) !== null` (wired to upstream), return `workflow` unchanged.
      - If `ref` is already in `stage.inputs`: remove it from `stage.inputs`.
      - If `ref` is not in `stage.inputs`: append `{ ref, label: defaultLabel || portName }` to `stage.inputs` **and** delete `portName` from `node.inputs` so the port is no longer fixed in YAML!
    - **Output toggle (`direction === "output"`)**: toggle `{ ref, label: defaultLabel || portName }` in `stage.outputs`.
  - [x] Add `updateStageFieldLabelInWorkflow(workflow: Workflow, stageId: string, direction: "input" | "output", ref: string, label: string): Workflow` (trims label; sets `label: trimmed || null`).
  - [x] **Automatic reference cleanup across existing mutations** in `mutations.ts` / `WorkflowEditor.tsx`:
    - `deleteNodeFromWorkflow`: strip any `$${nodeId}.*` entries from all `stages[*].inputs` and `stages[*].outputs`.
    - `deleteStageFromWorkflow`: when reassigning nodes from `targetStageId` to `reassignTarget`, move matching `$${nid}.*` stage `inputs`/`outputs` declarations to `reassignTarget` (deduplicating refs).
    - Node stage reassignment (`NodeInspector` stage `<select>`): strip or move `$${nodeId}.*` stage field declarations from the old stage to the new stage.
    - Wiring an input (`connectNodes` / `onBindReference`) or setting a fixed literal on a starred port: if `$${nodeId}.${portName}` is wired to an upstream output, automatically remove `$${nodeId}.${portName}` from `stages[stageId].inputs`.

#### P3.2: 2-Tier Inspector Ports & 1-Click `★` Pin UI (`NodeInspector.tsx`, `StageInspectorPanel.tsx`, `WorkflowEditor.tsx`, `StepperView.tsx`)
- **What to build**:
  - [x] Thread `onToggleStagePort?: (nodeId: string, portName: string, direction: "input" | "output", defaultLabel?: string) => void` and `onUpdateStageFieldLabel?: (stageId: string, direction: "input" | "output", ref: string, label: string) => void` from `WorkflowEditor.tsx` into `NodeInspector`, `StageInspectorPanel`, and editor `StepperView`.
  - [x] In `NodeInspector.tsx` (**Inputs / Parameters**):
    - Identify `starredInput = currentStage?.inputs?.find(f => f.ref === `$${nodeId}.${port.name}`)`.
    - Partition `ports.inputs` into **Primary** (`Boolean(ref)` wired, `Boolean(starredInput)`, `port.required && port.default == null`, `rawVal !== undefined`, `isDynamicExtra`, or `Boolean(records)`) vs. **Optional Defaults** (unwired, unstarred, optional ports with defaults and `rawVal === undefined` in editor mode).
    - Render Primary ports at full contrast first; if Optional Defaults is non-empty, render a subtle muted divider (`Optional defaults (N)`) with `--text-tertiary` port names below it.
    - On each non-validator input port in Editor mode (`!effectiveReadOnly && onToggleStagePort`), render a compact `★` pin button (`data-testid={`inspector-star-input-${port.name}`}`, `aria-pressed={Boolean(starredInput)}`, `aria-label={starredInput ? `Remove ${port.name} from stage inputs` : `Expose ${port.name} in stage inputs`}`, disabled when `Boolean(ref)` wired, colored `var(--color-warning)` `#ffa726` when active, `var(--text-tertiary)` when inactive).
    - When `Boolean(starredInput)` in Editor mode, show a compact `"Stage input"` badge + inline stage `label` input (`data-testid={`inspector-stage-input-label-${port.name}`}`) instead of writing a conflicting fixed literal into `node.inputs`.
  - [x] In `NodeInspector.tsx` (**Outputs**):
    - Identify `starredOutput = currentStage?.outputs?.find(f => f.ref === `$${nodeId}.${out.name}`)`.
    - In Editor mode (`!effectiveReadOnly && onToggleStagePort`), render the `★` pin button (`data-testid={`inspector-star-output-${out.name}`}`, `aria-pressed={Boolean(starredOutput)}`, `aria-label={starredOutput ? `Remove ${out.name} from stage outputs` : `Feature ${out.name} in stage outputs`}`) plus optional inline `label` edit when starred.
  - [x] In `StageInspectorPanel.tsx`:
    - Add a compact **Exposed Stage Fields** `PropertiesBox` showing starred `inputs` and `outputs` for `selectedStageId` with editable `label` inputs and `x` unpin buttons (or muted empty hint *"Star ports on an operation to feature them in this stage"*).

#### P3.3: Collapse Untouched Optional Defaults on Graph Nodes (`WorkflowNode.tsx`)
- **Problem**: `WorkflowNode.tsx` (lines 95–97, 378–534) renders a widget pill/textarea for *every* unwired port, bloating universal 8–10 input operations on the canvas.
- **What to build**:
  - [x] In `ui/src/graph/WorkflowNode.tsx`:
    - Partition `unwiredInputs` into:
      1. `primaryWidgets`: ports where `Boolean(stageInputs?.[port.name])` (starred), `port.required && port.default == null`, `spec.inputs?.[port.name] !== undefined` (explicitly set), `Boolean(nodeDiff?.changedInputs?.[port.name])`, or (during a run, `Boolean(records)`) where input source is not `"default"` or port is in `stageInputs`.
      2. `defaultWidgets`: remaining untouched optional ports that have defaults.
    - For starred ports (`stageInputs?.[port.name]`) in Editor mode (`!records`), render a read-only pill showing `<FeatherIcon name="star" size={10} />` + `stageInputs[port.name]` (`Stage input`) so typing on the canvas card cannot accidentally write into `node.inputs` and invalidate the starred declaration.
    - Keep `defaultWidgets` **collapsed by default** (`const [showDefaults, setShowDefaults] = useState(false)`) whenever `defaultWidgets.length > 0`, rendering a compact muted toggle button (`data-testid={`node-toggle-defaults-${nodeId}`}`, `+ ${defaultWidgets.length} default${defaultWidgets.length === 1 ? "" : "s"}` / `Hide defaults`) at the bottom of `.flow-node-widgets`. Keep socket handles in `.flow-node-sockets` unchanged so every port remains wireable on the canvas!

---

### Phase 4 — Agent Stage-Curation Guidance & `plynx validate` Lint (`FEAT-AGT-7`)

*(Disjoint Python & docs changes: `packages/plynx/src/plynx/workflow/validator.py` and `docs/AGENT_GUIDE.md`.)*

#### P4.1: Non-Blocking Stage Hygiene Warnings (`validator.py`)
- **What to build**:
  - [x] In `packages/plynx/src/plynx/workflow/validator.py`, add `_check_stage_field_hygiene(workflow: Workflow, issues: list[ValidationIssue]) -> None` and call it from `validate_workflow`:
    1. `STAGE_MAX_RECOMMENDED_INPUTS = 6`: If `len(stage.inputs) > 6`, append `ValidationIssue(severity="warning", stage_id=stage_id, message=f"Stage '{stage_id}' exposes {len(stage.inputs)} stage inputs (> 6); keep 1-4 primary run inputs in stages.{stage_id}.inputs and assign defaults on node ports for optional knobs")`.
    2. `STAGE_MAX_RECOMMENDED_OUTPUTS = 3`: If `len(stage.outputs) > 3`, append `ValidationIssue(severity="warning", stage_id=stage_id, message=f"Stage '{stage_id}' features {len(stage.outputs)} stage outputs (> 3); feature 1-2 primary deliverables in stages.{stage_id}.outputs (secondary outputs remain available under 'View all outputs')")`.
    3. `STAGE_MAX_RECOMMENDED_LABEL_LEN = 40`: For each declaration in `stage.inputs` and `stage.outputs`, if `declaration.label` contains `\n`/`\r` or `len(declaration.label) > 40`, append `ValidationIssue(severity="warning", stage_id=stage_id, message=f"Stage '{stage_id}' label for {declaration.ref!r} is {len(declaration.label)} chars (or multiline); use a concise 2-4 word label (<= 28 chars)")`.
  - [x] Verify all existing `examples/workflows/*.yaml` and `docs/` YAML snippets produce **zero** warnings under `validate_workflow`.

#### P4.2: Concise Port & Stage Curation Rules (`docs/AGENT_GUIDE.md`)
- **What to build**:
  - [x] Update `docs/AGENT_GUIDE.md` (keeping `## Workflow`, `## Pack`, `## Run` headings intact for `plynx agent-guide --section` and `tests/test_docs_snippets.py`!):
    - Under `### Workflow design` / `### Workflow YAML`:
      - Instruct agents to expose only **1–4 primary operator inputs** in `stages.<id>.inputs` (bind defaults on `nodes.<id>.inputs` or rely on Python port defaults for advanced filter/tuning knobs so Stepper stays uncluttered).
      - Feature **1–2 primary deliverables** per stage in `stages.<id>.outputs` (do not list intermediate debug/count ports; they remain inspectable via *View all outputs*).
      - Keep `label` values to **short noun phrases (`2–4` words, `<= 28` chars)**, never prose sentences.
    - Under `## Pack`:
      - Instruct agents to use concise `1–2` word `snake_case` port names (`repo`, `state`, `limit`), give optional filter/tuning ports sensible Python defaults, and **never** emit duplicate scalar + file output ports for the same payload unless downstream wiring requires both.
      - Update the `RepeatText` snippet (`docs/AGENT_GUIDE.md` lines 108–130) to return a single `out_file: TextFile` output instead of duplicating `text: str` + `out_file: TextFile`.

---

### Phase 5 — Docs Sync, Test Suites & Full Packaging Gate

#### P5.1: Documentation Updates
- [ ] Update `docs/UI_STYLE.md` (sections 4, 5, 6, 7): resizable `.PropertiesBar` (`340px` default, `localStorage`, `@container` columns) and `LogsPanel`, frontier-only stage auto-open + `manuallyToggled`, `.stage-field` `22rem` stack + muted labels + recessed multi-line output boxes + compact `22px` actions, Graph `WorkflowNode` collapsed optional defaults, 1-click `★` stage port pinning in `NodeInspector` / `StageInspectorPanel`, bounded inline sidebar previews (`FEAT-UI-9`), and modal backdrop/`Escape` guards + resize/maximize (`FEAT-UI-10`..`11`).
- [ ] Update `docs/PROTOCOL.md` (validation warnings table/section for stage field hygiene lint) and `CHANGELOG.md` (`## [Unreleased]`).

#### P5.2: Automated Test Coverage
- [ ] **Vitest (`ui/src/**/*.test.tsx`)**:
  - `LogsPanel.test.tsx` & `NodeInspector.test.tsx`: drag-resizing + double-click reset + `localStorage` persistence (`FEAT-UI-8`), bounded `InlineOutputPreview` truncation + `"Preview full output"` trigger (`FEAT-UI-9`), 2-tier primary vs. optional-default port grouping, and `★` stage input/output pinning (`FEAT-UI-12`).
  - `ArtifactPreviewDialog.test.tsx` & `RunInputsForm.test.tsx` & `WorkflowEditor.test.tsx`: `pointerdown`-verified backdrop dismissal, `Escape` dismissal, dirty-form dismissal blocking (`FEAT-UI-10`), and modal Maximize/Restore + resize clamping (`FEAT-UI-11`).
  - `StepperView.test.tsx`: frontier-only stage auto-open (Stage 1 collapses when Stage 2 runs/waits; `manuallyToggled` Stage 1 stays open; Draft mode keeps stages open; collapsed output count badge; boxed vs. inline scalar rendering; collapsible `Optional inputs (N)`). *Note: update `StepperView.test.tsx` line 591+ if needed while preserving `Preview ${label}` / `Download ${label}` role queries.*
  - `mutations.test.ts` & `GraphView.test.tsx`: `toggleStagePortInWorkflow` (unfixing `node.inputs[port]` on star, blocking wired inputs, cleaning up `$node.port` on node delete / stage move / wire bind) and `WorkflowNode` `+ N defaults` toggle.
- [ ] **Pytest (`tests/`)**:
  - `tests/test_stage_declarations.py`: test `> 6` stage inputs warning, `> 3` stage outputs warning, `> 40`-char / multiline stage label warning, and `0` warnings across all `examples/workflows/*.yaml`.
  - `tests/test_docs_snippets.py`: verify full & sectioned `plynx agent-guide` and all doc snippets pass.
- [ ] **Playwright E2E (`ui/e2e/smoke.spec.ts`)**:
  - Update lines 334–338 where `first` completed stage now auto-collapses when `last` stage enters `WAITING`: assert `first` is collapsed by default (`not.toHaveAttribute("open")`) with `1 output` summary, click `first`'s `<summary>` to expand it, verify `Preview Message file` / `Download Message file` and focus return still pass, and add an assertion for modal backdrop/maximize or `.PropertiesBar` resize handle visibility.

#### P5.3: Final Verification Gate (Must Pass 100% Before PR)
- [ ] Run from `/home/khaxis/workspace/plynx`:
  ```bash
  uv run ruff check
  uv run ruff format --check
  uv run mypy
  uv run pytest
  uv run python scripts/gen_ts_types.py --check
  cd ui && npm run lint && npm run typecheck && npm test
  cd /home/khaxis/workspace/plynx && uv run python scripts/build.py
  uv run pytest tests/test_wheel.py
  cd ui && npm run test:e2e
  ```
