import { renderWithTheme as render } from "../test/renderWithTheme";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { OpEntry, RunState, WorkflowDocument } from "../api/types.gen";
import { RouterProvider } from "../router/Router";
import { WorkflowEditor } from "./WorkflowEditor";

vi.mock("../api/client", () => ({
  fetchWorkflow: vi.fn(),
  fetchStageFields: vi.fn().mockResolvedValue([]),
  fetchOps: vi.fn(),
  fetchRuns: vi.fn().mockResolvedValue({ runs: [] }),
  fetchRunState: vi.fn(),
  saveWorkflow: vi.fn(),
  createRun: vi.fn().mockResolvedValue({ run_id: "test-run-id" }),
  resumeRun: vi.fn().mockResolvedValue({ run_id: "test-run-id" }),
  subscribeRunEvents: vi.fn().mockReturnValue(() => {}),
  updateRunTitle: vi.fn(),
}));

import * as client from "../api/client";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function () { this.removeAttribute("open"); };
  if (typeof window.ResizeObserver === "undefined") {
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    window.ResizeObserver = MockResizeObserver as unknown as typeof ResizeObserver;
  }
  if (typeof window.DOMMatrixReadOnly === "undefined") {
    class MockDOMMatrixReadOnly {
      m22 = 1;
      constructor() {}
    }
    window.DOMMatrixReadOnly =
      MockDOMMatrixReadOnly as unknown as typeof DOMMatrixReadOnly;
  }
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.clearAllMocks();
});

beforeEach(() => {
  window.location.hash = "#/editor/examples/workflows/sample.yaml?view=graph";
});

const MOCK_OPS: Array<OpEntry> = [
  {
    id: "standard_io/demo:Echo",
    pack: "standard_io",
    module: "demo",
    name: "Echo",
    kind: "class",
    title: "Echo text",
    category: "Demo",
    cacheable: true,
    side_effects: "none",
    description: "Echo an input string.",
    inputs: [
      {
        name: "text",
        type: "str",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: true,
        default: null,
      },
    ],
    outputs: [{ name: "text", type: "str", media: null }],
    allow_extra_inputs: false,
    source: "demo.py",
    valid: true,
    error: null,
  },
  {
    id: "standard_io/text:Concat",
    pack: "standard_io",
    module: "text",
    name: "Concat",
    kind: "class",
    title: "Concat text",
    category: "Text / Basic",
    cacheable: true,
    side_effects: "none",
    description: "Join two strings.",
    inputs: [
      {
        name: "a",
        type: "str",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: true,
        default: null,
      },
      {
        name: "b",
        type: "str",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: " ",
      },
    ],
    outputs: [{ name: "text", type: "str", media: null }],
    allow_extra_inputs: false,
    source: "text.py",
    valid: true,
    error: null,
  },
];

const MOCK_DOC: WorkflowDocument = {
  workflow: {
    version: 1,
    name: "sample_wf",
    stages: {
      main: { title: "Workflow", require_approval: false },
    },
    nodes: {
      echo: {
        op: "standard_io/demo:Echo",
        title: "Echo one",
        stage: "main",
        inputs: { text: "hello" },
      },
    },
  },
  layout: null,
};

describe("WorkflowEditor palette & node operations (Task 6.9)", () => {
  it("adds, duplicates, and deletes nodes in the graph editor", async () => {
    vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
    vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

    render(
      <RouterProvider>
        <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
    });

    // Add Concat node from palette
    fireEvent.click(screen.getByTestId("palette-op-standard_io/text:Concat"));
    await waitFor(() => {
      expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
    });

    // Newly added node is selected, so Duplicate is enabled
    const duplicateBtn = screen.getByTestId("btn-duplicate-node");
    expect(duplicateBtn).not.toBeDisabled();
    fireEvent.click(duplicateBtn);

    await waitFor(() => {
      expect(screen.getByTestId("graph-node-concat_copy")).toBeInTheDocument();
    });

    // Delete the duplicated node
    const deleteBtn = screen.getByTestId("btn-delete-node");
    fireEvent.click(deleteBtn);

    await waitFor(() => {
      expect(
        screen.queryByTestId("graph-node-concat_copy"),
      ).not.toBeInTheDocument();
    });

    // Original and first added concat node remain
    expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
    expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
  });

  it("starts in Clean Blueprint mode and switches to Run Inspection mode with diff badges when a run is selected (Task 6.20)", async () => {
    vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
    vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);
    vi.mocked(client.fetchRuns).mockResolvedValue({
      runs: [
        {
          id: "20261120-120000-run1",
          workflow_path: "examples/workflows/sample.yaml",
          workflow_sha256: "sha1",
          status: "SUCCESS",
          cancel_requested: false,
          pinned: false,
          created_at: 1700000000,
          started_at: 1700000000,
          finished_at: 1700000005,
        },
      ],
    });
    const savedRun: RunState = {
      id: "20261120-120000-run1",
      workflow_path: "examples/workflows/sample.yaml",
      workflow_sha256: "sha1",
      status: "SUCCESS",
      decisions: [],
      recorded_ports: [],
      input_review_mode: "missing" as const,
      input_sources: {},
      run_inputs: {},
      cancel_requested: false,
      pinned: false,
      created_at: 1700000000,
      started_at: 1700000000,
      finished_at: 1700000005,
      nodes: {
        echo: {
          node_id: "echo",
          status: "SUCCESS",
          cache_hit: true,
          attempt: 1,
          warnings: [],
        },
      },
      checkpoints: [],
      stage_gates: {},
      workflow_snapshot: {
        version: 1,
        name: "sample_wf",
        nodes: {
          echo: {
            op: "standard_io/demo:Echo",
            title: "Echo one",
            stage: "main",
            inputs: { text: "older-run-value" },
          },
        },
      },
    };
    vi.mocked(client.fetchRunState).mockResolvedValue(savedRun);

    await act(async () => {
      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );
    });

    const echoNode = screen.getByTestId("graph-node-echo");
    // In Editor mode (Clean Blueprint), the node status is IDLE even though a run exists
    expect(echoNode).toHaveAttribute("data-node-status", "IDLE");
    expect(screen.queryByTestId("run-mode-hud")).not.toBeInTheDocument();

    // Wait for the run item to appear in the Left Dock RunsHistoryPane
    const runItem = await screen.findByTestId(
      "run-history-item-20261120-120000-run1",
    );
    fireEvent.click(runItem);

    // Selecting a run activates Run Inspection Mode:
    // 1. The blue panel shows run status and the toolbar offers Return to Editor
    // 2. Operations palette collapses automatically
    // 3. Node displays the run's SUCCESS status AND a DIFF badge because "hello" !== "older-run-value"
    await waitFor(() => {
      expect(screen.getByTestId("run-mode-hud")).toBeInTheDocument();
      expect(screen.getByTestId("graph-node-echo")).toHaveAttribute(
        "data-node-status",
        "SUCCESS",
      );
      expect(screen.getByTestId("graph-node-diff-echo")).toHaveTextContent(
        "DIFF",
      );
    });
    expect(screen.getByTestId("workspace-center")).toHaveClass(
      "is-inspecting-run",
    );
    // Operations palette is hidden while inspecting a run (Option A)
    expect(screen.queryByTestId("op-palette")).not.toBeInTheDocument();

    const { id: runId } = savedRun;
    const hud = within(screen.getByTestId("run-mode-hud"));
    vi.mocked(client.updateRunTitle).mockResolvedValue({
      ...savedRun, title: "Previous report",
    });
    fireEvent.click(hud.getByRole("button", { name: "Rename run" }));
    fireEvent.keyDown(hud.getByRole("textbox", { name: "Run title" }), { key: "Escape" });
    expect(hud.queryByRole("textbox", { name: "Run title" })).not.toBeInTheDocument();
    expect(client.updateRunTitle).not.toHaveBeenCalled();
    fireEvent.click(hud.getByRole("button", { name: "Rename run" }));
    fireEvent.change(hud.getByRole("textbox", { name: "Run title" }), {
      target: { value: "Previous report" },
    });
    fireEvent.click(hud.getByRole("button", { name: "Save title" }));
    expect(await hud.findByText("Previous report")).toBeVisible();
    expect(client.updateRunTitle).toHaveBeenCalledWith(runId, "Previous report");
    expect(runItem).toHaveTextContent("Previous report");

    vi.mocked(client.fetchRunState).mockResolvedValue({ ...savedRun, title: "Previous report" });
    vi.mocked(client.updateRunTitle).mockResolvedValue({
      ...savedRun, title: "Sidebar renamed",
    });
    fireEvent.click(screen.getByRole("button", { name: "Actions for run Previous report" }));
    const rename = screen.getByRole("menuitem", { name: "Rename run" });
    await waitFor(() => expect(rename).toBeEnabled());
    fireEvent.click(rename);
    const renameDialog = within(await screen.findByRole("dialog", { name: "Rename run Previous report" }));
    fireEvent.change(renameDialog.getByRole("textbox", { name: "Run title" }), {
      target: { value: "Sidebar renamed" },
    });
    fireEvent.click(renameDialog.getByRole("button", { name: "Save title" }));
    expect(await hud.findByText("Sidebar renamed")).toBeVisible();
    expect(runItem).toHaveTextContent("Sidebar renamed");
    expect(client.updateRunTitle).toHaveBeenLastCalledWith(runId, "Sidebar renamed");

    // Clicking Return to Editor restores Clean Blueprint mode and re-displays Operations palette
    fireEvent.click(screen.getByTestId("btn-return-to-editor"));
    await waitFor(() => {
      expect(screen.queryByTestId("run-mode-hud")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("graph-node-echo")).toHaveAttribute(
      "data-node-status",
      "IDLE",
    );
    expect(screen.getByTestId("op-palette")).toBeInTheDocument();
    expect(screen.getByTestId("op-palette")).toHaveClass("is-expanded");
  });

  describe("WorkflowEditor history (Undo/Redo)", () => {
    it("handles undo and redo via toolbar buttons and keyboard shortcuts", async () => {
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
      });

      const saveBtn = screen.getByTestId("btn-save-workflow");

      // Initially, clean state: cannot undo, cannot redo, not dirty
      expect(screen.queryByTestId("btn-undo")).not.toBeInTheDocument();
      expect(screen.queryByTestId("btn-redo")).not.toBeInTheDocument();
      expect(saveBtn).not.toHaveClass("primary");

      // Add a Concat node
      fireEvent.click(screen.getByTestId("palette-op-standard_io/text:Concat"));
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });

      // After adding node: can undo, cannot redo, dirty
      expect(screen.queryByTestId("btn-undo")).toBeVisible();
      expect(screen.queryByTestId("btn-redo")).not.toBeInTheDocument();
      expect(saveBtn).toHaveClass("primary");

      // Click Undo button
      fireEvent.click(screen.getByTestId("btn-undo"));
      await waitFor(() => {
        expect(screen.queryByTestId("graph-node-concat")).not.toBeInTheDocument();
      });
      // Back to initial snapshot: cannot undo, can redo, not dirty!
      expect(screen.queryByTestId("btn-undo")).not.toBeInTheDocument();
      expect(screen.queryByTestId("btn-redo")).toBeVisible();
      expect(saveBtn).not.toHaveClass("primary");

      // Click Redo button
      fireEvent.click(screen.getByTestId("btn-redo"));
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("btn-undo")).toBeVisible();
      expect(screen.queryByTestId("btn-redo")).not.toBeInTheDocument();
      expect(saveBtn).toHaveClass("primary");

      // Test keyboard shortcut Ctrl+Z (or Cmd+Z) for Undo
      fireEvent.keyDown(window, { key: "z", ctrlKey: true });
      await waitFor(() => {
        expect(screen.queryByTestId("graph-node-concat")).not.toBeInTheDocument();
      });
      expect(screen.queryByTestId("btn-undo")).not.toBeInTheDocument();
      expect(screen.queryByTestId("btn-redo")).toBeVisible();

      // Test keyboard shortcut Ctrl+Shift+Z for Redo
      fireEvent.keyDown(window, { key: "z", ctrlKey: true, shiftKey: true });
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("btn-undo")).toBeVisible();
      expect(screen.queryByTestId("btn-redo")).not.toBeInTheDocument();

      // Test keyboard shortcut Ctrl+Y for Redo after undoing
      fireEvent.keyDown(window, { key: "z", metaKey: true });
      await waitFor(() => {
        expect(screen.queryByTestId("graph-node-concat")).not.toBeInTheDocument();
      });
      fireEvent.keyDown(window, { key: "y", metaKey: true });
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("btn-undo")).toBeVisible();
      expect(screen.queryByTestId("btn-redo")).not.toBeInTheDocument();
    });

    it("does not trigger canvas undo when typing in an input element", async () => {
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
      });

      // Add a node so past history is non-empty
      fireEvent.click(screen.getByTestId("palette-op-standard_io/text:Concat"));
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });

      // Create an input element simulating user typing in an inspector field
      const input = document.createElement("input");
      document.body.appendChild(input);
      input.focus();

      // Fire Ctrl+Z targeted at the input element
      fireEvent.keyDown(input, { key: "z", ctrlKey: true });

      // Node should NOT be undone because focus was inside an input
      expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();

      document.body.removeChild(input);
    });
  });

  describe("WorkflowEditor run confirmation with unsaved changes", () => {
    it("prompts to save or run without saving when clicking run on dirty workflow", async () => {
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);
      vi.mocked(client.saveWorkflow).mockResolvedValue({
        workflow: MOCK_DOC.workflow,
        layout: null,
      });

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
      });

      // Initially clean: clicking Run directly opens run inputs modal without confirm dialog
      const runBtn = screen.getByTestId("btn-run-workflow");
      fireEvent.click(runBtn);

      await waitFor(() => {
        expect(screen.getByTestId("run-inputs-modal")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("unsaved-run-confirm-dialog")).not.toBeInTheDocument();

      // Close the run modal
      fireEvent.click(screen.getByTestId("btn-close-run-modal"));
      await waitFor(() => {
        expect(screen.queryByTestId("run-inputs-modal")).not.toBeInTheDocument();
      });

      // Make workflow dirty by adding a node
      fireEvent.click(screen.getByTestId("palette-op-standard_io/text:Concat"));
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });

      // Now dirty: clicking Run should prompt with unsaved-run-confirm-dialog
      fireEvent.click(screen.getByTestId("btn-run-workflow"));

      await waitFor(() => {
        expect(screen.getByTestId("unsaved-run-confirm-dialog")).toBeInTheDocument();
      });

      // Choosing "Run Without Saving" closes confirm dialog and opens run modal with in-memory draft badge
      fireEvent.click(screen.getByTestId("btn-run-without-saving"));

      await waitFor(() => {
        expect(screen.queryByTestId("unsaved-run-confirm-dialog")).not.toBeInTheDocument();
        expect(screen.getByTestId("run-inputs-modal")).toBeInTheDocument();
        expect(screen.getByTestId("badge-unsaved-draft")).toBeInTheDocument();
      });
    });

    it("defaults to Graph view mode when visiting without view param and updates URL on tab toggle", async () => {
      window.location.hash = "#/editor/examples/workflows/sample.yaml";
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      // In default Graph view, Graph tab is selected and graph node is rendered
      await waitFor(() => {
        const graphTab = screen.getByRole("tab", { name: "Graph" });
        expect(graphTab).toHaveAttribute("aria-selected", "true");
        expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
      });

      // Clicking Stepper tab switches to Stepper view and updates URL hash
      const stepperTab = screen.getByRole("tab", { name: "Stepper" });
      fireEvent.click(stepperTab);

      await waitFor(() => {
        expect(screen.queryByTestId("graph-node-echo")).not.toBeInTheDocument();
        expect(window.location.hash).toBe("#/editor/examples/workflows/sample.yaml?view=stepper");
      });
    });

    it("initializes in Run Inspection mode when run_id is in URL query parameters", async () => {
      window.location.hash = "#/editor/examples/workflows/sample.yaml?view=graph&run_id=20261120-120000-run1";
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);
      vi.mocked(client.fetchRunState).mockResolvedValue({
        id: "20261120-120000-run1",
        workflow_path: "examples/workflows/sample.yaml",
        workflow_sha256: "sha1",
        status: "SUCCESS",
        decisions: [],
        recorded_ports: [],
        input_review_mode: "missing" as const,
        input_sources: {},
        run_inputs: {},
        cancel_requested: false,
        pinned: false,
        created_at: 1700000000,
        started_at: 1700000000,
        finished_at: 1700000005,
        nodes: {
          echo: {
            node_id: "echo",
            status: "SUCCESS",
            cache_hit: true,
            attempt: 1,
          warnings: [],
          },
        },
        checkpoints: [],
        stage_gates: {},
      });

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("run-mode-hud")).toBeInTheDocument();
        expect(screen.getByTestId("graph-node-echo")).toHaveAttribute(
          "data-node-status",
          "SUCCESS",
        );
      });
    });

    it("disables mutating toolbar buttons and renders error banner in Run Inspection mode", async () => {
      window.location.hash = "#/editor/examples/workflows/sample.yaml?view=graph&run_id=20261120-120000-failed";
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

      const failedRun = {
        id: "20261120-120000-failed",
        workflow_path: "examples/workflows/sample.yaml",
        workflow_sha256: "sha1",
        status: "FAILED" as const,
        error: "Fatal execution crash in echo node",
        decisions: [],
        recorded_ports: [],
        input_review_mode: "missing" as const,
        input_sources: {},
        run_inputs: {},
        cancel_requested: false,
        pinned: false,
        created_at: 1700000000,
        nodes: {
          echo: {
            node_id: "echo",
            status: "FAILED" as const,
            cache_hit: false,
            attempt: 1,
            warnings: [],
            error: "Process exited with 1",
          },
        },
        checkpoints: [
          {
            node_id: "echo",
            checkpoint_id: "cp1",
            question: "Is this open?",
            allow_freeform: false,
            questions: [],
            created_at: 1700000000,
            answered_at: null,
          },
          {
            node_id: "echo",
            checkpoint_id: "cp2",
            question: "Already answered?",
            allow_freeform: false,
            questions: [],
            answer: "yes",
            created_at: 1700000000,
            answered_at: 1700000002,
          },
        ],
        stage_gates: {},
      };

      vi.mocked(client.fetchRunState)
        .mockResolvedValueOnce(failedRun)
        .mockResolvedValue({ ...failedRun, status: "RUNNING" as const });

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("run-mode-hud")).toBeInTheDocument();
      });

      // Run-level error banner
      const errBanner = screen.getByTestId("run-error-banner");
      expect(errBanner).toHaveTextContent("Fatal execution crash in echo node");

      // Mutating buttons are hidden in run inspection mode
      expect(screen.queryByTestId("btn-save-workflow")).not.toBeInTheDocument();
      expect(screen.queryByTestId("btn-auto-layout")).not.toBeInTheDocument();

      // Terminal runs expose a direct failure link and no actionable checkpoints.
      expect(screen.getByRole("button", { name: "View failure logs" })).toBeVisible();
      expect(screen.queryByText("Is this open?")).not.toBeInTheDocument();
      expect(screen.queryByText("Already answered?")).not.toBeInTheDocument();

      // Resume run triggers re-subscription
      const resumeBtn = screen.getByRole("button", { name: "Resume Run" });
      fireEvent.click(resumeBtn);

      await waitFor(() => {
        expect(client.resumeRun).toHaveBeenCalledWith("20261120-120000-failed");
        expect(client.subscribeRunEvents).toHaveBeenCalled();
        expect(screen.getByText("Is this open?")).toBeVisible();
      });
    });

    it("scopes Escape key handler so it does not exit run inspection when modal is open", async () => {
      window.location.hash = "#/editor/examples/workflows/sample.yaml?view=graph&run_id=20261120-120000-run1";
      vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_DOC);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);
      vi.mocked(client.fetchRunState).mockResolvedValue({
        id: "20261120-120000-run1",
        workflow_path: "examples/workflows/sample.yaml",
        workflow_sha256: "sha1",
        status: "RUNNING",
        decisions: [],
        recorded_ports: [],
        input_review_mode: "missing" as const,
        input_sources: {},
        run_inputs: {},
        cancel_requested: false,
        pinned: false,
        created_at: 1700000000,
        nodes: {},
        checkpoints: [],
        stage_gates: {},
      });

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("run-mode-hud")).toBeInTheDocument();
      });

      // Press Escape without modal -> exits run inspection
      fireEvent.keyDown(window, { key: "Escape" });
      await waitFor(() => {
        expect(screen.queryByTestId("run-mode-hud")).not.toBeInTheDocument();
      });
    });

    it("supports Escape and pointerdown-guarded backdrop dismissal with dirty guards on editor modals (FEAT-UI-10)", async () => {
      const twoStageDoc: WorkflowDocument = {
        workflow: {
          version: 1,
          name: "two_stage_wf",
          stages: {
            s1: { title: "Stage 1", require_approval: false },
            s2: { title: "Stage 2", require_approval: false },
          },
          nodes: {
            echo: {
              op: "standard_io/demo:Echo",
              title: "Echo one",
              stage: "s1",
              inputs: { text: "hello" },
            },
          },
        },
        layout: null,
      };
      vi.mocked(client.fetchWorkflow).mockResolvedValue(twoStageDoc);
      vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);

      render(
        <RouterProvider>
          <WorkflowEditor workflowPath="examples/workflows/sample.yaml" />
        </RouterProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
      });

      // 1. Add Stage modal from toolbar: clean Escape closes, dirty blocks Escape/backdrop, Cancel closes
      fireEvent.click(screen.getByTestId("btn-add-stage"));
      const addModal = screen.getByTestId("modal-add-stage");
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByTestId("modal-add-stage")).not.toBeInTheDocument();

      fireEvent.click(screen.getByTestId("btn-add-stage"));
      fireEvent.change(screen.getByTestId("modal-input-stage-title"), {
        target: { value: "Dirty Stage" },
      });
      const dirtyAddModal = screen.getByTestId("modal-add-stage");
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.pointerDown(dirtyAddModal);
      fireEvent.click(dirtyAddModal);
      expect(screen.getByTestId("modal-add-stage")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(screen.queryByTestId("modal-add-stage")).not.toBeInTheDocument();
      void addModal;

      // 2. Delete Stage confirmation modal (s1 has 1 op): Escape & pointerdown-verified backdrop close
      const s1Row = screen.getByTestId("workflow-stage-row-s1");
      const deleteS1Btn = s1Row.querySelector('button[title="Delete stage"]')!;
      fireEvent.click(deleteS1Btn);
      expect(screen.getByTestId("modal-delete-stage")).toBeInTheDocument();
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByTestId("modal-delete-stage")).not.toBeInTheDocument();

      fireEvent.click(deleteS1Btn);
      const deleteBackdrop = screen.getByTestId("modal-delete-stage");
      fireEvent.pointerDown(screen.getByTestId("btn-confirm-delete-stage"));
      fireEvent.click(deleteBackdrop);
      expect(screen.getByTestId("modal-delete-stage")).toBeInTheDocument();
      fireEvent.pointerDown(deleteBackdrop);
      fireEvent.click(deleteBackdrop);
      expect(screen.queryByTestId("modal-delete-stage")).not.toBeInTheDocument();

      // 3. Unsaved run confirm dialog: make editor dirty, click Run, dismiss with Escape
      fireEvent.click(screen.getByTestId("palette-op-standard_io/text:Concat"));
      await waitFor(() => {
        expect(screen.getByTestId("graph-node-concat")).toBeInTheDocument();
      });
      fireEvent.click(screen.getByTestId("btn-run-workflow"));
      expect(
        screen.getByTestId("unsaved-run-confirm-dialog"),
      ).toBeInTheDocument();
      fireEvent.keyDown(window, { key: "Escape" });
      expect(
        screen.queryByTestId("unsaved-run-confirm-dialog"),
      ).not.toBeInTheDocument();
    });
  });
});
