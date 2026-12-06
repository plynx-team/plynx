# UI Style & Invariants (PLynx v2)

Visual, interaction, and styling invariants for `ui/`.

## 1. Design Tokens & Theme

- **Tokens**: Defined in `ui/src/index.css`. Photoshop-inspired neutral dark gray (`--bg-app: #1e1e1e`, `--bg-canvas: #232323`, `--bg-panel: #2b2b2b`) and blue accents (`--color-primary: #2680eb`). Never use default Tailwind `slate-*` or `emerald-*`.
- Use the system sans stack (`var(--font-sans)`) for labels and values. Use the system monospace stack (`var(--font-mono)`) for IDs, paths, and code.
- **Scrollbars**: Custom 8px rounded scrollbars styled with `var(--bg-app)` and `var(--border-default)`.

## 2. Icons & Assets

- **Icons**: Render via typed `<FeatherIcon name="..." size={16} />` from `feather-icons` package with `stroke="currentColor"`. No static SVG icon files or `img` icon tags.
- **Brand Assets**: Only `logo.png` and `favicon.png` under `ui/public/`.

## 3. Application Shell & Top Navigation

- **Layout**: Full-viewport desktop IDE (`100vh`, flex column, `overflow: hidden`, no outer padding or centered wrappers).
- **Header (`.Header`)**: Fixed 40px bar with logo, navigation links (`Workflows`, `Runs`), and subtle bottom border.
- **Control Panel (`.control-panel`)**: 40px toolbar with segmented view toggles (`Graph`, `Stepper`, `Runs`) and action buttons (`Save`, `Run`, `Auto Layout`, etc.).

## 4. Unified Workspace (3-Pane Docked Layout)

- **Left Dock (250px)**: Two collapsible accordion sections:
  - *Runs & Mode* (`RunsHistoryPane`): Pinned `Working Draft` at top, followed by paginated runs of the workflow.
  - *Operations* (`.hub-panel`): Search input, stage selector, and draggable operation cards. The `write` badge sits below the operation title in the center column. Collapses automatically in Run Inspection mode.
- **Center Workspace**:
  - *Editor Mode*: Clean blueprint canvas (`var(--bg-canvas)`), neutral headers, draggable nodes.
  - *Run Inspection Mode*: Read-only snapshot overlay with inset status border, HUD banner (`Inspecting Run #<id>`), run diffs (`NOT IN RUN`, `DIFF`), and a collapsible logs drawer in Stepper and Graph. Read-only port values show the selected run’s submission or execution record, including cache hits. A missing record displays as unavailable. Cleaned-up artifacts retain their digest and have no preview action.
- **Right Dock (300px, `.PropertiesBar`)**:
  - The editor shows workflow, stage or node properties. Graph run inspection uses the stage selected on the canvas or in the **Stage** selector. Selecting an Op shows its stage and exposes Op properties under **Technical details**.

## 5. Graph Canvas & Node Cards

- **Canvas**: React Flow with `#232323` background, `#383838` grid dots, subtle dashed stage group frames (`StageGroupNode`), and bottom-left watermark.
- **Node Cards (`.flow-node`)**: 240px wide, rounded corners (10px), status-tinted Blender-style header with status icon, rotating border glow animation when `RUNNING`, socket zone (type-colored circular handle dots), and pill widget zone for unwired inputs.
- Graph cards collapse untouched optional inputs under **+ N defaults**. Keep every socket visible. Pinned inputs show their stage label in a read-only pill. During run inspection, keep overrides, changed inputs and unavailable values visible.
- **Edges** use the source port's socket color, falling back to the target port when the source port is unavailable. URL ports use teal. Run inspection animates active edges, shows upstream failures in red, and uses dashed lines after canceled or blocked sources.
- Selecting an operation emphasizes incoming and outgoing edges and dims unrelated edges. In the editor, selecting an edge takes priority and highlights it in blue. Stage and validator selections show the base edge styles.

## 6. Stepper Stage Cards

- Use one vertically stacked panel per stage with a subtle border and a semibold title. The editor shows a single muted **Draft** status. The cards start with the read-only **Inputs** preview and keep **Technical details** collapsed by default.
- Keep **Needs your attention**, **Inputs**, **Outputs**, and **Technical details** in that order when present. Use the same label and value columns for inputs and outputs. Stack the label above its value when the rows have less than `32rem` of available width. Wrap long labels and values within their columns. Put inline media in the value column and **Preview** and **Download** below it. Limit image height to `10rem` and keep its aspect ratio.
- During a run, Stepper stage headers show the title, text status, blocker, completed count and running count. Stages needing attention open automatically. Each card can stay open while another is inspected. **Technical details** groups **Operations**, **Activity** and configured **Stage settings**. Selecting an operation opens **Inputs** in the properties dock, or below its list in a narrow pane. The inspector also offers **Outputs**. Selecting a run operation in either view opens its logs in the bottom pane. **View failure logs** opens the failed operation on stderr.
- During `WAITING_FOR_USER`, waiting stages have an amber outline. Sibling cards dim while remaining interactive. Hovering or focusing a dimmed card raises its opacity. Selecting an operation restores full opacity to its stage. Reduced-motion settings disable the transition.
- Stepper cards and Graph properties share **Needs your attention**. Requests follow durable arrival order. Independent requests can be answered in any order. Each batch stays together. Input review appears in **Inputs** with **Start stage** as the primary action. End-of-stage approval uses **Approve & Continue**. Keep unsubmitted values and uploads across view and stage changes.
- Stage forms preserve the authored field order and labels, with the port name as the fallback. Include the node ID when input labels repeat. Append unlisted required fields in descriptor order. Use a text field, select, checkbox, or file picker for the corresponding port. Give bounded numbers a slider and an exact entry. Show submitted values as regular-weight text and name whitespace-only values, such as **1 space**.
- Show available featured results in declaration order, or the first produced operation output if none are featured. Show text excerpts, thumbnails, and audio controls inline. Use the filename for other files. **View all outputs** expands the remaining recorded outputs. Graph sockets identify the same exposed inputs and featured outputs. The Graph stage selector includes implicit `main` even when the canvas has no frame for it.
- **Activity** shows warnings, reports and decisions with links to their operations. The live approval shows the reason and expandable input bindings, additions, rewires and output retargets. Graph keeps resolved requests under **History**. A successful repair adds a separate **Change applied** entry. Historical proposal diffs are deferred.
- In the operation inspector, show primary inputs first and group untouched optional inputs under **Optional defaults**. Star a declared input or output to expose it in its stage. Pinning an input clears its fixed value. Wired inputs must be unbound first. Edit labels in the operation inspector or under **Exposed Stage Fields** in stage properties. Moving a node carries its fields to the new stage. Deleting a node removes its declarations, and wiring or fixing an input removes its input pin. Use labeled controls, the blue primary action, Feather icons, and text status alongside status colors. Give keyboard focus a visible outline. The stage validator has a soft cyan pulse while running. Reduced-motion settings keep the outline static.
- Use contextual operation properties and keep authored controls and results inside their owning stage. [Photoshop workspace](https://helpx.adobe.com/photoshop/desktop/get-started/learn-the-basics/workspace-overview.html) · [ComfyUI App Mode](https://docs.comfy.org/interface/app-mode)

## 7. List Pages & Modals

- **List Pages (`/workflows`, `/runs`)**: Search bar, table headers, monospace run IDs/paths, and status badges.
- The artifact preview opens as a modal with a filename and a download action. Close it with the close button or Escape to return focus to **Preview**. Binary files, `Directory` outputs, text artifacts exceeding 2 MiB, and media artifacts (`pdf`, `image`, `audio`) exceeding 50 MiB suppress inline and modal previews and expose direct download instead.
- Scalar results that contain a single HTTP(S) URL appear as links in stage outputs. Plain-text previews link HTTP(S) URLs in the text. Links open in a new tab with `rel="noopener noreferrer"`.
