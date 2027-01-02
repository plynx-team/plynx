# UI Style & Invariants (PLynx v2)

Visual, interaction, and styling invariants for `ui/`.

## 1. Design Tokens & Theme

- **Theme preference** follows live OS color-scheme changes (`prefers-color-scheme`) until the user toggles Day or Night, after which the explicit choice persists across reloads under `plynx:ui:theme`. Before first paint, the page sets the resolved `data-theme` and native `color-scheme` on the root element.
- **Tokens** in `ui/src/index.css` provide neutral charcoal surfaces and blue accents for Night. Day uses a narrow range of neutral grays for the canvas, panels, header and cards, ordered from darkest to lightest. Status and port colors use darker accents; every run/node status (`PENDING` indigo via `--color-status-pending`, `RUNNING`/`BUILDING_ENVIRONMENT` cyan via `--color-status-running`, `WAITING_FOR_USER` amber via `--color-status-in-queue`, `SUCCESS` green via `--color-status-success`, `FAILED` red via `--color-status-failed`, `CANCELED`/`BLOCKED` magenta via `--color-status-canceled`) shares its semantic token across badges, history icons, Graph node headers/icons, and MiniMap nodes. Use semantic tokens for colors and `--radius-control` (5px) for form fields and compact buttons. Avoid default Tailwind `slate-*` and `emerald-*` colors.
- Use the system sans stack (`var(--font-sans)`) for labels and values. Use the system monospace stack (`var(--font-mono)`) for IDs, paths, and code.
- **Scrollbars**: Custom 8px rounded scrollbars styled with `var(--bg-app)` and `var(--border-default)`.

### Pack widget styling API v1

PLynx owns frame placement and spacing around the widget content. The v1 base stylesheet provides a themed background, typography, native controls and visible keyboard focus. The frame adds 6 CSS pixels of padding for mini views and 12 for full views. Use normal HTML labels and focusable elements. Packs that need edge-to-edge content can set `--plynx-widget-frame-padding: 0px` on `:root`.

The iframe automatically fits its document body and padding, growing or shrinking when content changes. Both views have a 24-pixel minimum. Mini views cap at 128 pixels. Full views cap at 90% of the dynamic viewport height or the space available inside the dialog. Let controls wrap and let excess content scroll inside the iframe. Omit `mini` when a useful preview cannot fit. PLynx then shows a value summary, an inline-preview message and **Open in full**.

For layouts that scale to the iframe viewport, set `--plynx-widget-sizing: viewport` on `:root` to use the host's 56-pixel mini or 440-pixel full default. Size the content with `calc(100vh - 2 * var(--plynx-widget-frame-padding))` to account for the inset. A widget can also call `plynxWidget.fitContent(element)` to measure a specific element plus the frame padding.

All public CSS variables start with `--plynx-widget-`. The host sends resolved values for Day and Night and applies them to the existing document root along with the native `color-scheme`. Use the tokens below for widget internals, including margins, padding, and gaps. Host CSS variables, Tailwind utilities, and React component styles are private.

| Token suffix | Meaning |
| --- | --- |
| `surface`, `surface-raised`, `surface-inset` | Frame background, raised card or grid surface, inset field surface |
| `surface-button`, `surface-button-hover` | Default and hovered button surfaces |
| `text`, `text-muted`, `text-disabled`, `text-on-accent` | Body text, labels and secondary text, disabled control text, text on a solid accent |
| `accent`, `accent-selected`, `error` | Active controls and emphasis, selected surface, error or invalid state |
| `font-sans`, `font-mono` | System UI and monospace font stacks |
| `font-size-sm`, `font-size-base`, `font-size-lg` | Small, body, and large text. Currently 12, 14, and 16 px |
| `font-weight-regular`, `font-weight-semibold`, `line-height` | Body and label weights (400 and 600), unitless text line height (1.4) |
| `space-1` through `space-5` | Increasing internal spacing scale. Currently 4, 6, 8, 12, and 16 px |
| `border-width`, `border-color`, `border-color-strong`, `border-radius` | Default separator/control stroke (1 px), standard and emphasized border colors, control corner radius (5 px) |
| `focus-color`, `focus-width`, `focus-offset` | Keyboard outline color, thickness (2 px), and distance from the control edge (2 px) |

The styling major version is independent of the record schema version. Within v1, token names and meanings stay stable. Resolved values may change with the host theme and design. PLynx may add tokens, so packs should accept additional entries. When a name is deprecated, the host will publish it as an alias with the same resolved value and meaning through the end of that major version, and the token table will identify its replacement. V1 has no deprecated names yet.

The Chromium suite runs the [v1 compatibility fixture](../tests/fixtures/color_widgets/workflows/style_v1.yaml) in Day and Night and tests an additive token update with the same pack assets.

The [RGB review example](AGENT_GUIDE.md#widgets) uses native controls and v1 spacing, type, and border tokens. Its full view displays the declared PNG reference using the host's artifact grant. Field controls are disabled during read-only inspection.

## 2. Icons & Assets

- **Icons**: Render via typed `<FeatherIcon name="..." size={16} />` from `feather-icons` package with `stroke="currentColor"`. No static SVG icon files or `img` icon tags.
- **Brand Assets**: Only `logo.png` and `favicon.png` under `ui/public/`. In Day, a filter darkens the header logo and its wordmark.

## 3. Application Shell & Top Navigation

- **Layout**: Full-viewport desktop IDE (`100vh`, flex column, `overflow: hidden`, no outer padding or centered wrappers).
- **Header (`.Header`)**: Fixed 40px bar with logo, navigation links (`Workflows`, `Runs`), and subtle bottom border. A single Sun/Moon theme toggle button sits beside the version at the top right, showing the icon and label for the theme it will switch to.
- **Control Panel (`.control-panel`)**: The top toolbar wraps view toggles and available workflow and run actions, including **Duplicate run** and **Reset Operation**. In Graph, it also holds the run layout toggle.

## 4. Unified Workspace (3-Pane Docked Layout)

- **Left Dock (250px)**: Two collapsible accordion sections:
  - *Runs & Mode* (`RunsHistoryPane`): Pinned `Working Draft` at top, followed by paginated runs showing each run's title (defaulting to its run ID) and timestamp, with an inline pencil rename button on the right across from the selected idle run's title.
  - *Operations* (`.hub-panel`): Search input, stage selector, and draggable operation cards. The `write` badge sits below the operation title in the center column. Collapses automatically in Run Inspection mode.
- **Center Workspace (`min-width: 360px`)**:
  - *Editor Mode*: Clean blueprint canvas (`var(--bg-canvas)`), neutral headers, draggable nodes.
  - *Run Inspection Mode*: Read-only snapshot overlay with inset status border, a blue **Inspecting Run** panel above the canvas with the run title, ID, status and parent ID for copies, run diffs (`NOT IN RUN`, `DIFF`), and a collapsible, drag-resizable bottom `LogsPanel` drawer (**All** by default, plus `stdout`, `stderr`, and `Agent Turns`; `192px` default, `96px` to `60vh`, persisted in `localStorage` under `plynx:ui:logsHeight`, double-click top sash to reset) in Stepper and Graph. The **All** tab renders ordered entries from `GET .../logs/all` with Day/Night source badges (`stdout` muted, `stderr` amber, `Agent` blue or red on failure and clickable to open **Agent Turns**, `attempt` horizontal divider), plus a compact notice when inspecting legacy runs without recorded cross-stream order. Read-only port values show the selected run’s submission or execution record, including cache hits. A missing record displays as unavailable. Cleaned-up files retain their digest. A directory manifest stays browsable when individual blobs are missing.
- **Right Dock (`340px` default, `.PropertiesBar`)**:
  - Drag-resizable via a `4px` left-edge sash (`280px` to `min(720px, 45vw)`, persisted in `localStorage` under `plynx:ui:propertiesWidth`, double-click sash to reset; disabled when rendered inline inside a `< 760px` Stepper pane). Declares `container: properties-bar / inline-size` so `.ParameterItem` uses `minmax(96px, 140px) minmax(0, 1fr)` and stacks to one column below `290px`.
  - The editor shows workflow, stage, or node properties. In Graph run inspection, nothing selected shows the active stage, selecting a stage on the canvas or in the **Stage** selector shows that stage (with its operations under **Technical details**), and selecting an operation or stage validator shows only that node's properties (reset receipts, its own open checkpoints when the run is active, provenance, metadata, inputs, and outputs in Graph port order) with no stage panel or **Technical details** wrapper. Inline text/JSON/Markdown/CSV output previews in `NodeInspector` fetch up to `2 KiB` via HTTP `Range` and cap excerpts to `8` lines or `400` characters, offering **Preview full output** to open `ArtifactPreviewDialog` when truncated.

## 5. Graph Canvas & Node Cards

- The canvas uses React Flow’s `BackgroundVariant.Cross` pattern with 4px plus signs on a 24px grid, subtle dashed stage frames, and a bottom-left watermark. The grid, controls, minimap, and port colors follow the active Day or Night theme.
- **Node Cards (`.flow-node`)**: 240px wide, rounded corners (10px), status-tinted Blender-style header with status icon, rotating border glow animation when `RUNNING`, socket zone (type-colored circular handle dots), and pill widget zone for unwired inputs.
- Graph cards (`WorkflowNode`) collapse untouched optional inputs under **+ N default(s)** (**Hide defaults** when expanded) while keeping every socket visible. Star-pinned stage inputs show a `★` icon and their stage label in a read-only pill. During run inspection, keep overrides, changed inputs, and unavailable values visible.
- **Edges** use the source port's socket color, falling back to the target port when the source port is unavailable. URL ports use teal. Run inspection animates active edges, shows upstream failures in red, and uses dashed lines after canceled or blocked sources.
- **Operation progress** (`OperationProgress`, shared by both views) appears only when the operation reports it through `plynx_sdk.progress`: a `3px` bar on the bottom edge of the Graph card header, and a `4px` bar under the operation name in a Stepper operation row. The text shows the label, count and postfix.

  | State | Display |
  |---|---|
  | Running, total known | Bar. Percentage on a Graph card, elapsed time in a Stepper row |
  | Running, total unknown | No bar or percentage. Elapsed time and a spinner (the header spinner on a Graph card) |
  | Running, no update for 60 seconds | Adds "last update 3m ago". Never "stalled" |
  | Failed or canceled | Bar stays with "Stopped at 143/400", red after a failure |
  | Any other status or a cache hit | Nothing |

  The bar uses `--color-status-running` or `--color-status-failed` and moves over 0.3 seconds, without motion under `prefers-reduced-motion`. It has `role="progressbar"` with a label, and omits values for an unknown total. Each view runs one timer, only while a running operation reports progress. **Overall Progress** stays green.
- Selecting an operation emphasizes incoming and outgoing edges and dims unrelated edges. In the editor and run inspector, selecting an edge takes priority and highlights it in blue. Stage and validator selections show the base edge styles.

## 6. Stepper Stage Cards

- Use one vertically stacked panel per stage with a subtle border and a semibold title. The editor shows a single muted **Draft** status. The cards start with the read-only **Inputs** preview and keep **Technical details** collapsed by default.
- Keep **Needs your attention**, **Inputs**, **Outputs**, and **Technical details** in that order when present. Use subtle row dividers and shared label/value columns (`minmax(7rem, min(30%, 11rem)) minmax(0, 1fr)`) with muted semibold secondary labels (`var(--text-secondary)`). Stack the label above its value when `.stage-fields` has less than `22rem` (`352px`) of available width. Wrap long labels and values within their columns. Render short single-line scalars (`<= 120` chars) and single HTTP(S) URLs inline beside compact `22px` **Preview** and **Download** actions; wrap multi-line scalars, text/Markdown/JSON/CSV excerpts, and non-previewable filenames inside a recessed `max-h-24` output box with compact `22px` actions; put inline media (`image` up to `10rem` height keeping aspect ratio, `audio`) in the value column with compact `22px` **Preview** and **Download** below it.
- During a run, Stepper stage headers show the title, text status, blocker, completed count, running count, and ready output count (`N output` / `N outputs`). Only the active frontier stage (first waiting/actionable, else failed, else running, else latest stage with completed nodes or outputs; single-stage runs and Draft mode stay open) and stages needing attention open automatically, collapsing earlier completed stages unless the user manually toggled a card (`manuallyToggled`), which preserves the card's state across live updates. **Technical details** groups **Operations**, **Activity** and configured **Stage settings**. Selecting an operation opens **Inputs** in the properties dock, or below its list in a narrow pane. The inspector also offers **Outputs**. Selecting a run operation in either view opens its logs in the bottom pane on **All** by default. **View failure logs** selects the failed operation and opens its **All** log stream.
- During `WAITING_FOR_USER`, waiting stages have an amber outline. Sibling cards dim while remaining interactive. Hovering or focusing a dimmed card raises its opacity. Selecting an operation restores full opacity to its stage. Reduced-motion settings disable the transition.
- Checkpoint cards, stage activity, and Agent Turns preserve line breaks and indentation in question text.
- Stepper cards and Graph properties share **Needs your attention**. Requests follow durable arrival order. Independent requests can be answered in any order. Each batch stays together. Input review appears in **Inputs** with **Start stage** as the primary action. End-of-stage approval uses **Approve & Continue**. Keep unsubmitted values and uploads across view and stage changes.
- For a nullable stage input, **Clear parameter** submits an explicit `null` and overrides any preset or default.
- Stage forms preserve the authored field order and labels, with the port name as the fallback. Include the node ID when input labels repeat. Append unlisted required fields in descriptor order. Use a text field, select, checkbox, or compact single-row drag-target file picker (path input + **Upload** button) for the corresponding port. Give bounded numbers a slider and an exact entry. Typed ports with a registered widget mount `mini` inline (or a compact summary when `full`-only, or `mini` plus the generic schema editor when `mini`-only is read-only during editing), share one unsaved draft with **Open in full** whenever `full` exists (including read-only outputs and history), and fall back to the value/schema display when a renderer is missing or fails. When a stage has primary fields and more than 3 total fields, keep fields with authored presets visible and collapse the remaining optional defaults under **Optional inputs (N)** (auto-opened on edits or validation errors). Show submitted values as regular-weight text, label authored presets with a `preset` badge and mute operation defaults with a `default` badge, clamp multi-line or `> 160`-char values inside a `max-h-16` recessed box, and name whitespace-only values, such as **1 space**.
- Show available featured results in declaration order, or the first produced operation output if none are featured. Show text excerpts, thumbnails, and audio controls inline. Use the filename for other files. **View all outputs** expands the remaining recorded outputs. Graph sockets identify the same exposed inputs and featured outputs. The Graph stage selector includes implicit `main` even when the canvas has no frame for it.
- **Activity** shows warnings, reports and decisions with links to their operations. The live approval shows the reason and expandable input bindings, additions, rewires and output retargets. Graph keeps resolved requests under **History**. A successful repair adds a separate **Change applied** entry. Historical proposal diffs are deferred.
- In `NodeInspector`, show primary inputs first and group untouched optional inputs under **Optional defaults (N)**. Click the `★` pin button on a declared input or output to expose or feature it in its stage. Pinning preserves the node’s literal as an editable preset. Unbind a wired input before pinning it. Edit labels inline in `NodeInspector` or under **Exposed Stage Fields** in `StageInspectorPanel` (which also offers `x` unpinning). Moving a node carries its fields to the new stage. Deleting a node removes its declarations, and wiring an input removes its pin. Use labeled controls, the blue primary action, Feather icons, and text status alongside status colors. Give keyboard focus a visible outline. The stage validator has a soft cyan pulse while running. Reduced-motion settings keep the outline static.
- Use contextual operation properties and keep authored controls and results inside their owning stage. [Photoshop workspace](https://helpx.adobe.com/photoshop/desktop/get-started/learn-the-basics/workspace-overview.html) · [ComfyUI App Mode](https://docs.comfy.org/interface/app-mode)

## 7. List Pages & Modals

- Show each run's title (defaulting to its `run_id` when unset, with no separate visible `#run_id` label) in the left Runs history pane, the Runs list, the **Inspecting Run** banner, and the run detail toolbar. The launch form has an optional single-line **Run title** field limited to 120 characters. Idle runs can be renamed in place via the pencil icon across from the title in the left Runs history pane (for the selected run) and in both run inspection headers. Enter saves, Escape cancels, and clearing the title falls back to `run_id`.
- **List Pages (`/workflows`, `/runs`)**: Search bar, table headers, monospace run IDs/paths, and status badges.
- The **Run Workflow** dialog and backdrop cover the application header, including when maximized. The dialog title bar and footer stay visible while the workflow details and first stage inputs scroll. The footer contains **Run title**, **Force re-run**, **Cancel** and **Start Run**.
- Read-only and confirmation modals (`ArtifactPreviewDialog`, unsaved-run confirmation, delete-stage confirmation) dismiss on `Escape` or a `pointerdown`-verified backdrop click (ignoring drags starting inside the dialog). Form modals (`RunInputsForm` launch modal, `NewWorkflowModal`, add-stage modal) allow `Escape` and `pointerdown`-verified backdrop dismissal only while clean and idle (`!isDirty && !busy`), keeping explicit **Cancel** and close (`X`) buttons active.
- `ArtifactPreviewDialog` and the `RunInputsForm` launch modal support 1-click **Maximize / Restore** (`calc(100vw - 2rem)` by `calc(100vh - 2rem)`) and right, bottom, and bottom-right drag-resizing (`[420px, vw - 32]` by `[280px, vh - 32]`, double-click handle to reset), persisting bounds in `localStorage` (`plynx:ui:previewModalBounds`, `plynx:ui:runModalBounds`).
- **Preview** opens the shared dialog in Graph and Stepper. Closing it returns focus to the initiating control. **Download** saves the original file. Files above their preview limit and unsupported files show a reason and a download action.
- A `Directory` shows a file count and total size in the inspector. The dialog lists immediate folders first and files second, with each group sorted by path. Breadcrumbs open ancestors. The filter searches paths throughout the current subtree and displays matches relative to the current folder. **Show more** adds 200 rows at a time. A missing file stays in the listing and shows an error when opened. **Download .zip** follows the 200 MiB total uncompressed size limit. Individual files have their own downloads.
- The gallery shows the full file path and the current position. **Previous**, **Next**, and the left and right arrow keys move among all previewable files in the listing order, including files below the visible rows. Text fields, media controls, and embedded reports receive their own keystrokes. **Back to folder** restores the folder, filter, row count, scroll position, and focus on the file that opened the gallery.
- HTML opens as an interactive report sized to the available space. **View source** displays the original HTML as plain text. **Open in new tab** preserves the inspector selection and opens HTML, images, audio, video, and PDFs directly in the browser. Other previewable files open in the PLynx viewer. For video and oversized HTML, image, audio, and PDF files, the link appears alongside **Download** in the output or directory listing. [Artifact responses and limits](PROTOCOL.md#10-rest-api)
- Image previews use the achromatic `--bg-app` surround in both themes. ANSI log colors use separate Day and Night palettes to keep colored output readable.
- Scalar results that contain a single HTTP(S) URL appear as links in stage outputs. Plain-text previews link HTTP(S) URLs in the text. Links open in a new tab with `rel="noopener noreferrer"`.
