# UI Style & Invariants (PLynx v2)

Visual, interaction, and styling invariants for `ui/`.

## 1. Design Tokens & Theme

- **Theme preference** defaults to System and follows live OS color-scheme changes. Choosing Day or Night overrides the OS. The header saves the choice under `plynx:ui:theme`. Before first paint, the page sets the resolved `data-theme` and native `color-scheme` on the root element.
- **Tokens** in `ui/src/index.css` provide neutral charcoal surfaces and blue accents for Night. Day uses achromatic pale gray surfaces, near-white cards, lighter shadows and darker status and port colors. Use semantic tokens for colors and `--radius-control` (5px) for form fields and compact buttons. Avoid default Tailwind `slate-*` and `emerald-*` colors.
- Use the system sans stack (`var(--font-sans)`) for labels and values. Use the system monospace stack (`var(--font-mono)`) for IDs, paths, and code.
- **Scrollbars**: Custom 8px rounded scrollbars styled with `var(--bg-app)` and `var(--border-default)`.

## 2. Icons & Assets

- **Icons**: Render via typed `<FeatherIcon name="..." size={16} />` from `feather-icons` package with `stroke="currentColor"`. No static SVG icon files or `img` icon tags.
- **Brand Assets**: Only `logo.png` and `favicon.png` under `ui/public/`. In Day, a filter darkens the header logo and its wordmark.

## 3. Application Shell & Top Navigation

- **Layout**: Full-viewport desktop IDE (`100vh`, flex column, `overflow: hidden`, no outer padding or centered wrappers).
- **Header (`.Header`)**: Fixed 40px bar with logo, navigation links (`Workflows`, `Runs`), and subtle bottom border. The System, Day and Night theme buttons sit beside the version at the top right.
- **Control Panel (`.control-panel`)**: The top toolbar wraps view toggles and available workflow and run actions, including **Duplicate run** and **Reset Operation**. In Graph, it also holds the run layout toggle.

## 4. Unified Workspace (3-Pane Docked Layout)

- **Left Dock (250px)**: Two collapsible accordion sections:
  - *Runs & Mode* (`RunsHistoryPane`): Pinned `Working Draft` at top, followed by paginated runs of the workflow.
  - *Operations* (`.hub-panel`): Search input, stage selector, and draggable operation cards. The `write` badge sits below the operation title in the center column. Collapses automatically in Run Inspection mode.
- **Center Workspace (`min-width: 360px`)**:
  - *Editor Mode*: Clean blueprint canvas (`var(--bg-canvas)`), neutral headers, draggable nodes.
  - *Run Inspection Mode*: Read-only snapshot overlay with inset status border, a blue **Inspecting Run** panel above the canvas with the run ID, status and parent ID for copies, run diffs (`NOT IN RUN`, `DIFF`), and a collapsible, drag-resizable bottom `LogsPanel` drawer (`stdout`, `stderr`, `Agent Turns`; `192px` default, `96px` to `60vh`, persisted in `localStorage` under `plynx:ui:logsHeight`, double-click top sash to reset) in Stepper and Graph. Read-only port values show the selected run’s submission or execution record, including cache hits. A missing record displays as unavailable. Cleaned-up artifacts retain their digest and have no preview action.
- **Right Dock (`340px` default, `.PropertiesBar`)**:
  - Drag-resizable via a `4px` left-edge sash (`280px` to `min(720px, 45vw)`, persisted in `localStorage` under `plynx:ui:propertiesWidth`, double-click sash to reset; disabled when rendered inline inside a `< 760px` Stepper pane). Declares `container: properties-bar / inline-size` so `.ParameterItem` uses `minmax(96px, 140px) minmax(0, 1fr)` and stacks to one column below `290px`.
  - The editor shows workflow, stage, or node properties. Graph run inspection uses the stage selected on the canvas or in the **Stage** selector. Selecting an Op shows its stage and exposes Op properties under **Technical details**. Inline text/JSON/Markdown/CSV output previews in `NodeInspector` fetch up to `2 KiB` via HTTP `Range` and cap excerpts to `8` lines or `400` characters, offering **Preview full output** to open `ArtifactPreviewDialog` when truncated.

## 5. Graph Canvas & Node Cards

- The canvas uses React Flow’s cross pattern with 4px plus signs on a 24px grid, subtle dashed stage frames, and a bottom-left watermark. The grid, controls, minimap, and port colors follow the active Day or Night theme.
- **Node Cards (`.flow-node`)**: 240px wide, rounded corners (10px), status-tinted Blender-style header with status icon, rotating border glow animation when `RUNNING`, socket zone (type-colored circular handle dots), and pill widget zone for unwired inputs.
- Graph cards (`WorkflowNode`) collapse untouched optional inputs under **+ N default(s)** (**Hide defaults** when expanded) while keeping every socket visible. Star-pinned stage inputs show a `★` icon and their stage label in a read-only pill. During run inspection, keep overrides, changed inputs, and unavailable values visible.
- **Edges** use the source port's socket color, falling back to the target port when the source port is unavailable. URL ports use teal. Run inspection animates active edges, shows upstream failures in red, and uses dashed lines after canceled or blocked sources.
- Selecting an operation emphasizes incoming and outgoing edges and dims unrelated edges. In the editor, selecting an edge takes priority and highlights it in blue. Stage and validator selections show the base edge styles.

## 6. Stepper Stage Cards

- Use one vertically stacked panel per stage with a subtle border and a semibold title. The editor shows a single muted **Draft** status. The cards start with the read-only **Inputs** preview and keep **Technical details** collapsed by default.
- Keep **Needs your attention**, **Inputs**, **Outputs**, and **Technical details** in that order when present. Use subtle row dividers and shared label/value columns (`minmax(7rem, min(30%, 11rem)) minmax(0, 1fr)`) with muted semibold secondary labels (`var(--text-secondary)`). Stack the label above its value when `.stage-fields` has less than `22rem` (`352px`) of available width. Wrap long labels and values within their columns. Render short single-line scalars (`<= 120` chars) and single HTTP(S) URLs inline beside compact `22px` **Preview** and **Download** actions; wrap multi-line scalars, text/Markdown/JSON/CSV excerpts, and non-previewable filenames inside a recessed `max-h-24` output box with compact `22px` actions; put inline media (`image` up to `10rem` height keeping aspect ratio, `audio`) in the value column with compact `22px` **Preview** and **Download** below it.
- During a run, Stepper stage headers show the title, text status, blocker, completed count, running count, and ready output count (`N output` / `N outputs`). Only the active frontier stage (first waiting/actionable, else failed, else running, else latest stage with completed nodes or outputs; single-stage runs and Draft mode stay open) and stages needing attention open automatically, collapsing earlier completed stages unless the user manually toggled a card (`manuallyToggled`), which preserves the card's state across live updates. **Technical details** groups **Operations**, **Activity** and configured **Stage settings**. Selecting an operation opens **Inputs** in the properties dock, or below its list in a narrow pane. The inspector also offers **Outputs**. Selecting a run operation in either view opens its logs in the bottom pane. **View failure logs** opens the failed operation on stderr.
- During `WAITING_FOR_USER`, waiting stages have an amber outline. Sibling cards dim while remaining interactive. Hovering or focusing a dimmed card raises its opacity. Selecting an operation restores full opacity to its stage. Reduced-motion settings disable the transition.
- Checkpoint cards, stage activity, and Agent Turns preserve line breaks and indentation in question text.
- Stepper cards and Graph properties share **Needs your attention**. Requests follow durable arrival order. Independent requests can be answered in any order. Each batch stays together. Input review appears in **Inputs** with **Start stage** as the primary action. End-of-stage approval uses **Approve & Continue**. Keep unsubmitted values and uploads across view and stage changes.
- Stage forms preserve the authored field order and labels, with the port name as the fallback. Include the node ID when input labels repeat. Append unlisted required fields in descriptor order. Use a text field, select, checkbox, or compact single-row drag-target file picker (path input + **Upload** button) for the corresponding port. Give bounded numbers a slider and an exact entry. When a stage has primary fields and more than 3 total fields, keep fields with authored presets visible and collapse the remaining optional defaults under **Optional inputs (N)** (auto-opened on edits or validation errors). Show submitted values as regular-weight text, label authored presets with a `preset` badge and mute operation defaults with a `default` badge, clamp multi-line or `> 160`-char values inside a `max-h-16` recessed box, and name whitespace-only values, such as **1 space**.
- Show available featured results in declaration order, or the first produced operation output if none are featured. Show text excerpts, thumbnails, and audio controls inline. Use the filename for other files. **View all outputs** expands the remaining recorded outputs. Graph sockets identify the same exposed inputs and featured outputs. The Graph stage selector includes implicit `main` even when the canvas has no frame for it.
- **Activity** shows warnings, reports and decisions with links to their operations. The live approval shows the reason and expandable input bindings, additions, rewires and output retargets. Graph keeps resolved requests under **History**. A successful repair adds a separate **Change applied** entry. Historical proposal diffs are deferred.
- In `NodeInspector`, show primary inputs first and group untouched optional inputs under **Optional defaults (N)**. Click the `★` pin button on a declared input or output to expose or feature it in its stage. Pinning preserves the node’s literal as an editable preset. Unbind a wired input before pinning it. Edit labels inline in `NodeInspector` or under **Exposed Stage Fields** in `StageInspectorPanel` (which also offers `x` unpinning). Moving a node carries its fields to the new stage. Deleting a node removes its declarations, and wiring an input removes its pin. Use labeled controls, the blue primary action, Feather icons, and text status alongside status colors. Give keyboard focus a visible outline. The stage validator has a soft cyan pulse while running. Reduced-motion settings keep the outline static.
- Use contextual operation properties and keep authored controls and results inside their owning stage. [Photoshop workspace](https://helpx.adobe.com/photoshop/desktop/get-started/learn-the-basics/workspace-overview.html) · [ComfyUI App Mode](https://docs.comfy.org/interface/app-mode)

## 7. List Pages & Modals

- **List Pages (`/workflows`, `/runs`)**: Search bar, table headers, monospace run IDs/paths, and status badges.
- Read-only and confirmation modals (`ArtifactPreviewDialog`, unsaved-run confirmation, delete-stage confirmation) dismiss on `Escape` or a `pointerdown`-verified backdrop click (ignoring drags starting inside the dialog). Form modals (`RunInputsForm` launch modal, `NewWorkflowModal`, add-stage modal) allow `Escape` and `pointerdown`-verified backdrop dismissal only while clean and idle (`!isDirty && !busy`), keeping explicit **Cancel** and close (`X`) buttons active.
- `ArtifactPreviewDialog` and the `RunInputsForm` launch modal support 1-click **Maximize / Restore** (`calc(100vw - 2rem)` by `calc(100vh - 2rem)`) and right, bottom, and bottom-right drag-resizing (`[420px, vw - 32]` by `[280px, vh - 32]`, double-click handle to reset), persisting bounds in `localStorage` (`plynx:ui:previewModalBounds`, `plynx:ui:runModalBounds`).
- `ArtifactPreviewDialog` shows the filename and a download action; closing it returns focus to **Preview**. Binary files, `Directory` outputs, text artifacts exceeding 2 MiB, and media artifacts (`pdf`, `image`, `audio`) exceeding 50 MiB suppress inline and modal previews and expose direct download instead.
- Image previews use the achromatic `--bg-app` surround in both themes. ANSI log colors use separate Day and Night palettes to keep colored output readable.
- Scalar results that contain a single HTTP(S) URL appear as links in stage outputs. Plain-text previews link HTTP(S) URLs in the text. Links open in a new tab with `rel="noopener noreferrer"`.
