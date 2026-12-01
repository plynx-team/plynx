# Stepper UI implementation plan

Follow-up to the [stage-first workflow plan](stage_first_workflow_plan.md). Reviewed at `ce475dd`, 2026-11-30. Complete the phases in order. The recommended models are coding agents for each phase. The workflow itself needs no model for this UI.

## Review

**Verdict — Request changes to the Stepper presentation.** The launch, stage handoff, and failure-log paths worked in Chromium. These four issues make routine use harder.

| Priority | What the user saw at `ce475dd` | Change |
|---|---|---|
| Should fix | Draft cards open on operations. Missing run state gives a draft node a strike-through and “NOT IN RUN”. The stage form is absent. `ui/src/stepper/StageCard.tsx:60`, `StepperView.tsx:68`, `NodeRow.tsx:37` | Lead with the next run’s input fields. Use one neutral Draft status. |
| Should fix | “Inputs used” hides the values the person entered and mixes them with internal ports. `ui/src/components/StageRunContent.tsx:121` | Show the stage submission in the card. Put consumed values with their operation. |
| Should fix | File results show a filename before Preview. All unfeatured results can be hidden, even when the stage produced a single result. `ui/src/components/StageRunContent.tsx:64` and `:179` | Show the result inline when supported. Give older workflows a visible result too. |
| Should fix | Selecting an operation opens logs as well as properties. Activity, History, and Technical details compete for space. `ui/src/stepper/StageCard.tsx:67`, `ui/src/components/RunInspector.tsx:139` | Give each operation one inspector. Keep stage-wide history inside Technical details. |

## Phase 1 — Draft and start form

Recommended model: `gpt-6.2-sol`, medium reasoning. This is mostly React form integration.

- [x] Load stage fields for the **in-memory draft** using `fetchStageFields`. Refresh on edits, discard stale responses, and show validation errors on the affected stage.
- [x] Show a read-only **Inputs** preview in Draft using the existing port controls and Python defaults. The launch form accepts edits for the current run and keeps the launch options and single submission.
- [x] Use the authored label or port name in descriptor order. Qualify duplicate labels with the node ID and keep zero, false, empty text, and unset distinct.
- [x] Collapse **Technical details** by default. Draft uses one neutral status. Expanded operations use neutral styling, and run comparison badges require a run comparison.
- [x] Verified in Chromium with [stage_example.yaml](../examples/workflows/stage_example.yaml). Compose shows Suffix (`join.b`, one space), then required `join.a`. Finish shows Ending. Launch asks for Compose only. Finish asks for Ending when it is ready.

Workflow-specific saved defaults remain in the backlog.

## Phase 2 — Visible run inputs and outputs

Recommended model: `gpt-6.2-astra`, high reasoning. Submitted values, consumed values, cache hits, and repaired outputs can differ.

- [x] Give each card a stable reading order: pending action, Inputs, Outputs, Technical details. When the pending action collects inputs, use the editable Inputs section once. After submission, show one read-only row per exposed field, including accepted defaults and uploaded filenames.
- [x] Read the selected run’s saved field and submission records. Use known run inputs and snapshot declarations as a fallback for older runs. Show unavailable values explicitly. Keep wired values and operation-only parameters in the inspector.
- [x] Show produced featured outputs immediately in authored order. Reuse the existing terminal-node snapshot refresh. If a stage declares no featured outputs, show its first available produced output in workflow order and put the rest under **View all outputs**. Exclude validator reports from this fallback.
- [x] Show short text directly, long text as an excerpt, images as bounded thumbnails, and supported audio with compact playback. Use a filename for other files. **Preview** opens the existing artifact dialog. Keep downloads and directory manifests available where supported. Load heavy previews on demand. Show the reason when an artifact is unavailable.
- [x] Make ready results visible on first open of a live or completed run, including earlier stages. Respect manual collapse and preserve focus and pending answers when new results arrive.
- [x] **Pass:** While Finish waits, read Compose’s submitted inputs and Draft message without opening details. See one result while another operation in the same stage still runs. Open and close Preview, finish the run, then reload and check the same values. Cover a cache hit, a retargeted output, and a cleaned-up file.

## Phase 3 — Technical details

Recommended model: `gpt-6.2-astra`, high reasoning. Selection, live events, run history, and the existing inspectors share state.

| Inside the disclosure | Interaction |
|---|---|
| **Operations** | Start with one row per node showing name and status. Include the validator when configured. Selecting a row opens its properties in the existing dock with **Inputs** and **Outputs**. In a run, selection also opens logs in the bottom pane. Show the selected operation name. On narrow layouts show the same inspector below the list. |
| **Activity** | Show the stage’s gates, questions, answers, warnings, validator reports, and repair decisions. Keep “repair approved” and “change applied” as distinct events. Link an event to its operation. |
| **Stage settings** | Show relevant approval and validator settings from the draft or selected run snapshot, including validator mode and graph-edit policy. Skip an empty section. |

- [x] Reuse `NodeInspector`, `LogsPanel`, and the existing decision records. Inputs lists the operation’s actual values and sources when known. Outputs lists all of its recorded ports. Logs opens stdout and stderr for the selected operation, preserving retry boundaries.
- [x] Keep a one-line failure summary and **View failure logs** on the stage face. Open that operation directly on Logs. Keep pending decisions and their required actions visible. Put resolved decisions under Activity. A stage-wide event belongs in Activity, and raw log lines stay with their producer.
- [x] In Draft, show operation definitions, bindings, and configured settings. In a run, read from its snapshot. Keep Graph’s controls working where it shares components with Stepper.
- [x] **Pass:** Select a healthy operation and inspect its inputs alongside the bottom log pane. Follow a failure to stderr in one click. Reopen a repaired run and find both the approval and its application. Inspect an earlier stage while a later stage retains an unsent answer and file.

## Phase 4 — Style guide and visual checks

Recommended model: `gpt-6.2-sol`, medium reasoning. Apply existing design tokens and verify the rendered screens.

- [ ] **Layout.** Use one vertical card per stage. Align Inputs and Outputs on the same label and value columns. Put media in the value column, with its actions below. Stack the label above the value when the inspector narrows the card. Preserve image aspect ratio and cap preview height so the next stage stays within reach.
- [ ] **Hierarchy.** Use the existing panel surfaces, one subtle border, a semibold stage title, and regular-weight values. Use the sans and mono tokens in `ui/src/index.css`. Reserve mono for IDs, paths, and code. Use the existing blue primary action, Feather icons, and text status labels. Keep Draft quiet.
- [ ] **Controls.** Text gets a text field, choices a select, booleans a checkbox, files a picker. A bounded number gets a slider plus exact entry. Render submitted values as readable text. Label meaningful whitespace, such as a single space, in read-only rows. Keep keyboard focus visible and return it to Preview when its dialog closes.
- [ ] **Visual references.** Borrow Photoshop’s contextual properties panel and ComfyUI App Mode’s selected controls and visible results. Keep both inputs and outputs inside the owning PLynx stage. [Photoshop workspace](https://helpx.adobe.com/photoshop/desktop/get-started/learn-the-basics/workspace-overview.html) · [ComfyUI App Mode](https://docs.comfy.org/interface/app-mode)
- [ ] Update [the shared style guide](../docs/UI_STYLE.md) alongside the UI. Replace the old Stepper section labels and align its font description with the actual CSS tokens. Update the affected user guide and smoke assertions.
- [ ] **Pass:** Inspect Draft, waiting, running with a result, completed, and failed at desktop width and with a narrow center pane. Check long labels, portrait images, keyboard navigation, and reduced motion. Run UI lint, typecheck, unit tests, production build, and Chromium smoke tests against the fresh build. Run repository checks from [AGENTS.md](../AGENTS.md) before commit.
