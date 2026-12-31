import "@testing-library/jest-dom/vitest";
import { describe, expect, it, vi, afterEach } from "vitest";
import { act, render, screen, fireEvent, cleanup, within } from "@testing-library/react";
import * as client from "../api/client";
import { StepperView } from "./StepperView";
import type { NodeProgress, NodeRunState, RunState, StageFields, WorkflowDocument } from "../api/types.gen";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mockWorkflowDoc: WorkflowDocument = {
  workflow: {
    version: 1,
    name: "Diamond Workflow",
    stages: {
      s1: { title: "1. Ingest Stage", require_approval: false },
      s2: { title: "2. Processing Stage", require_approval: true },
    },
    nodes: {
      source: {
        op: "standard_io/demo:ReadText",
        title: "Source Reader",
        stage: "s1",
      },
      branch_a: {
        op: "standard_io/demo:Echo",
        title: "Branch A",
        stage: "s2",
      },
      branch_b: {
        op: "standard_io/demo:Echo",
        title: "Branch B",
        stage: "s2",
      },
    },
  },
};

const mockRunState: RunState = {
  id: "run-diamond-123",
  workflow_path: "workflows/diamond.yaml",
  workflow_sha256: "hash",
  status: "RUNNING",
  decisions: [],
  recorded_ports: [],
  input_review_mode: "missing" as const,
  input_sources: {},
  run_inputs: {},
  cancel_requested: false,
  pinned: false,
  created_at: 1700000000,
  nodes: {
    source: {
      node_id: "source",
      status: "SUCCESS",
      cache_hit: true,
      attempt: 1,
      warnings: [],
      started_at: 1700000001,
      finished_at: 1700000002,
    },
    branch_a: {
      node_id: "branch_a",
      status: "RUNNING",
      cache_hit: false,
      attempt: 1,
      warnings: [],
      started_at: 1700000003,
    },
    branch_b: {
      node_id: "branch_b",
      status: "PENDING",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
  },
  checkpoints: [],
  stage_gates: {
    s2: {
      stage_id: "s2",
      occurrence_id: "approval-id",
      fields: [],
      kind: "approval",
      status: "WAITING",
      created_at: 1700000000,
    },
  },
};

describe("StepperView component (Task 6.3)", () => {
  it("renders stage cards with stage titles and progress", () => {
    render(
      <StepperView
        runState={mockRunState}
        workflowDoc={mockWorkflowDoc}
      />,
    );

    // Stage titles
    expect(screen.getByText("1. Ingest Stage")).toBeDefined();
    expect(screen.getByText("2. Processing Stage")).toBeDefined();

    // Stage progress indicators
    expect(screen.getByText("1/1 completed")).toBeDefined();
    expect(screen.getByText("0/2 completed")).toBeDefined();

    // Overall progress
    expect(screen.getByText(/1 of 3 nodes completed/)).toBeDefined();
  });

  it("focuses the waiting stage and keeps dimmed sibling stages interactive", () => {
    const run: RunState = {
      ...mockRunState,
      status: "WAITING_FOR_USER",
      workflow_snapshot: {
        ...mockWorkflowDoc.workflow,
        stages: {
          ...mockWorkflowDoc.workflow.stages,
          s3: { title: "3. Finish" },
        },
        nodes: {
          ...mockWorkflowDoc.workflow.nodes,
          finish: { op: "standard_io/demo:Echo", stage: "s3" },
        },
      },
      nodes: {
        ...mockRunState.nodes,
        branch_a: { ...mockRunState.nodes.branch_a, status: "SUCCESS" },
        branch_b: { ...mockRunState.nodes.branch_b, status: "SUCCESS" },
      },
    };
    render(<StepperView runState={run} />);

    const completed = screen.getByTestId("stage-card-s1");
    const waiting = screen.getByTestId("stage-card-s2");
    const pending = screen.getByTestId("stage-card-s3");
    expect(waiting).toHaveAttribute("data-waiting-focus", "true");
    expect(waiting).not.toHaveAttribute("data-dimmed");
    expect(completed).toHaveAttribute("data-dimmed", "true");
    expect(pending).toHaveAttribute("data-dimmed", "true");

    expect(completed).not.toHaveAttribute("open");
    fireEvent.click(within(completed).getByRole("heading", { name: "1. Ingest Stage" }));
    expect(completed).toHaveAttribute("open");
    fireEvent.click(within(completed).getByText("Technical details"));
    const source = within(completed).getByRole("button", { name: /source/i });
    expect(source).toBeVisible();
    fireEvent.click(source);
    expect(completed).not.toHaveAttribute("data-dimmed");
    expect(pending).toHaveAttribute("data-dimmed", "true");
  });

  it.each(["RUNNING", "SUCCESS"] as const)("leaves all stages undimmed when the run is %s", status => {
    render(<StepperView runState={{ ...mockRunState, status }} workflowDoc={mockWorkflowDoc} />);

    for (const stage of screen.getAllByTestId(/^stage-card-/)) {
      expect(stage).not.toHaveAttribute("data-dimmed");
      expect(stage).not.toHaveAttribute("data-waiting-focus");
    }
  });

  it("renders parallel nodes with status badges and cache_hit badges", () => {
    render(
      <StepperView
        runState={mockRunState}
        workflowDoc={mockWorkflowDoc}
      />,
    );

    // Nodes in stage 1
    expect(screen.getByText("source")).toBeDefined();
    expect(screen.getByText("• Source Reader")).toBeDefined();
    expect(screen.getByTestId("cache-hit-badge")).toBeDefined();
    expect(screen.getByText("cache hit")).toBeDefined();

    // Nodes in stage 2
    expect(screen.getByText("branch_a")).toBeDefined();
    expect(screen.getByText("• Branch A")).toBeDefined();
    expect(screen.getByText("branch_b")).toBeDefined();
    expect(screen.getByText("• Branch B")).toBeDefined();

    // Node statuses
    expect(screen.getAllByText("SUCCESS").length).toBeGreaterThan(0);
    expect(screen.getAllByText("RUNNING").length).toBeGreaterThan(0);
    expect(screen.getAllByText("PENDING").length).toBeGreaterThan(0);
  });

  it("shows a cached result during a sibling operation and preserves a manual collapse on refresh", () => {
    const workflow = { ...mockWorkflowDoc.workflow, nodes: {
      ...mockWorkflowDoc.workflow.nodes,
      branch_a: { op: "standard_io/demo:Echo", stage: "s1" },
    } };
    // s1 is the active RUNNING frontier stage (s2 has not entered its gate yet)
    const run: RunState = { ...mockRunState, stage_gates: {}, workflow_snapshot: workflow };
    const view = render(<StepperView runState={run} />);
    const card = screen.getByTestId("stage-card-s1");
    expect(card).toHaveAttribute("open");
    const result: RunState = { ...run, recorded_ports: [
      { node_id: "source", direction: "output", port: "text", status: "produced", value: { kind: "scalar", value: "Cached result" } },
    ] };
    view.rerender(<StepperView runState={result} />);
    expect(within(card).getByText("Cached result")).toBeVisible();
    expect(within(card).getByText("1 running")).toBeVisible();
    expect(within(card).getByText("1 output")).toBeVisible();
    fireEvent.click(within(card).getByRole("heading", { name: "1. Ingest Stage" }));
    expect(card).not.toHaveAttribute("open");
    view.rerender(<StepperView runState={{ ...result, recorded_ports: [
      { node_id: "branch_a", direction: "output", port: "text", status: "produced", value: { kind: "scalar", value: "Later result" } },
      ...result.recorded_ports,
    ] }} />);
    expect(card).not.toHaveAttribute("open");
    fireEvent.click(within(card).getByRole("heading", { name: "1. Ingest Stage" }));
    expect(within(card).getByText("Cached result")).toBeVisible();
    expect(within(card).getByText("Later result")).not.toBeVisible();
  });

  it("reads historical fields from the submission and uses the snapshot for legacy runs", () => {
    const workflow = { ...mockWorkflowDoc.workflow, stages: {
      s1: { require_approval: false, inputs: [{ ref: "$source.path", label: "Document" }, { ref: "$source.note" }] },
    } };
    const legacy: RunState = { ...mockRunState, workflow_snapshot: workflow,
      run_inputs: { "source.path": ".plynx/uploads/old.txt", "source.count": 0 },
      recorded_ports: [
        { node_id: "source", port: "internal", direction: "input", status: "consumed", value: { kind: "scalar", value: "internal" } },
      ],
    };
    const view = render(<StepperView runState={legacy} />);
    const card = within(screen.getByTestId("stage-card-s1"));
    fireEvent.click(card.getByRole("heading", { name: "s1" }));
    const inputs = within(card.getByRole("region", { name: "Inputs" }));
    expect(inputs.getByText("old.txt")).toBeVisible();
    expect(inputs.getByText("Unavailable")).toBeVisible();
    expect(inputs.getByText("0")).toBeVisible();
    expect(inputs.queryByText("internal")).toBeNull();
    view.rerender(<StepperView runState={{ ...legacy, decisions: [{
      stage_id: "s1", sequence: 1, occurrence_id: "review", kind: "input", outcome: "answered",
      fields: [{ ref: "$source.path", node_id: "source", name: "path", type: "file", source: "required",
        label: "Submitted document", required: true, nullable: false, default: null, has_preset: false, preset: null }],
      answer: { "source.path": ".plynx/uploads/reviewed.txt" }, input_sources: { "source.path": "api" },
      questions: [], historical_detail: "recorded", created_at: 1,
    }] }} />);
    expect(inputs.getByText("Submitted document")).toBeVisible();
    expect(inputs.getByText("reviewed.txt")).toBeVisible();
    expect(inputs.queryByText("old.txt")).toBeNull();
    expect(inputs.queryByText("count")).toBeNull();
  });

  it.each([
    ["https://example.com/pr/1", true],
    ["javascript:alert(1)", false],
    ["data:text/html,<b>Example</b>", false],
  ])("renders scalar output %s with safe link handling", (value, clickable) => {
    const run: RunState = {
      ...mockRunState,
      stage_gates: {},
      nodes: {
        ...mockRunState.nodes,
        branch_a: { ...mockRunState.nodes.branch_a, status: "PENDING" },
      },
      workflow_snapshot: mockWorkflowDoc.workflow,
      recorded_ports: [
        { node_id: "source", direction: "output", port: "text", status: "produced", value: { kind: "scalar", value } },
      ],
    };
    render(<StepperView runState={run} />);

    expect(screen.getByText(value)).toBeVisible();
    expect(screen.queryByTestId("stage-output-box-source.text")).toBeNull();
    const link = screen.queryByTestId("stage-output-link-source.text");
    if (clickable) {
      expect(link).toHaveAttribute("href", value);
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    } else {
      expect(link).not.toBeInTheDocument();
    }
  });

  it("handles node selection callback", () => {
    const onSelect = vi.fn();
    render(
      <StepperView
        runState={mockRunState}
        workflowDoc={mockWorkflowDoc}
        onSelectNode={onSelect}
      />,
    );

    fireEvent.click(screen.getByText("branch_a"));
    expect(onSelect).toHaveBeenCalledWith("branch_a");
  });

  it("renders NEW badge for operations present in run but removed from workflow", () => {
    const diff = {
      hasChanges: true,
      nodes: {
        removed_op: {
          nodeId: "removed_op",
          status: "new_in_run" as const,
          opChanged: false,
          runOp: "standard_io/demo:Echo",
          changedInputs: {},
        },
      },
      removedNodeIds: ["removed_op"],
    };

    const runStateWithRemovedOp: RunState = {
      ...mockRunState,
      nodes: {
        ...mockRunState.nodes,
        removed_op: {
          node_id: "removed_op",
          status: "SUCCESS",
          cache_hit: false,
          attempt: 1,
        warnings: [],
        },
      },
    };

    render(
      <StepperView
        runState={runStateWithRemovedOp}
        workflowDoc={mockWorkflowDoc}
        runDiff={diff}
      />,
    );

    expect(screen.getByText("removed_op")).toBeDefined();
    expect(screen.getByText("NEW")).toBeDefined();
  });

  it("opens the stage needing attention and keeps it open when a previous stage is expanded", () => {
    render(<StepperView runState={mockRunState} workflowDoc={mockWorkflowDoc} />);
    const first = screen.getByTestId("stage-card-s1");
    const waiting = screen.getByTestId("stage-card-s2");
    expect(first).not.toHaveAttribute("open");
    expect(waiting).toHaveAttribute("open");
    expect(within(waiting).getByText("Stage approval required")).toBeVisible();
    expect(within(waiting).getByText("1 running")).toBeVisible();
    fireEvent.click(within(first).getByText("1. Ingest Stage"));
    expect(first).toHaveAttribute("open");
    expect(waiting).toHaveAttribute("open");
    expect(within(first).getByText("COMPLETED")).toBeVisible();
  });

  it("renders clear draft mode banner when runState is null without fabricating a fake RUNNING run state", () => {
    render(
      <StepperView
        runState={null}
        workflowDoc={mockWorkflowDoc}
      />,
    );

    // Shows Draft banner instead of fake "Overall Progress" or "RUNNING"
    expect(screen.getByTestId("stepper-draft-banner")).toBeDefined();
    expect(screen.getAllByText("Draft")).toHaveLength(1);
    expect(screen.queryByText("Overall Progress")).toBeNull();
    expect(screen.queryByText("RUNNING")).toBeNull();
    expect(screen.queryByText("NOT IN RUN")).toBeNull();
    expect(screen.queryByText(/\d completed/)).toBeNull();
    expect(screen.getAllByText("Technical details").every(summary => !summary.closest("details")?.open)).toBe(true);

    // Renders defined stages in draft mode
    expect(screen.getByText("1. Ingest Stage")).toBeDefined();
    expect(screen.getByText("2. Processing Stage")).toBeDefined();
  });

  it("refreshes descriptors on edits and discards a late response for the previous draft", async () => {
    let finishFirstRequest: (fields: StageFields[]) => void = () => {};
    const fetchFields = vi.spyOn(client, "fetchStageFields").mockImplementationOnce(() =>
      new Promise(resolve => { finishFirstRequest = resolve; }),
    );
    const fields: StageFields[] = [{
      stage_id: "s2",
      inputs: [
        { ref: "$branch_a.text", node_id: "branch_a", name: "text", label: "Text", source: "declared", type: "str", nullable: false, required: false, default: "", has_preset: false, preset: null },
        { ref: "$branch_b.text", node_id: "branch_b", name: "text", label: "Text", source: "declared", type: "str", nullable: false, required: true, default: null, has_preset: false, preset: null },
        { ref: "$branch_a.count", node_id: "branch_a", name: "count", label: "count", source: "declared", type: "int", nullable: false, required: false, default: 0, has_preset: false, preset: null },
        { ref: "$branch_a.enabled", node_id: "branch_a", name: "enabled", label: "enabled", source: "declared", type: "bool", nullable: false, required: false, default: false, has_preset: false, preset: null },
      ],
      outputs: [],
    }];
    fetchFields.mockRejectedValueOnce(new client.StageFormError("Draft is invalid", {}, [
      { severity: "error", stage_id: "s1", message: "Invalid input declaration" },
    ], fields));
    const workflowPath = "workflows/diamond.yaml";
    const { rerender } = render(<StepperView workflowPath={workflowPath} workflowDoc={mockWorkflowDoc} />);
    const edited = { workflow: { ...mockWorkflowDoc.workflow, name: "Edited" } };
    rerender(<StepperView workflowPath={workflowPath} workflowDoc={edited} />);

    const first = within(screen.getByTestId("stage-card-s1"));
    const second = within(screen.getByTestId("stage-card-s2"));
    expect(await first.findByRole("alert")).toHaveTextContent("Invalid input declaration");
    expect(second.queryByRole("alert")).toBeNull();
    expect(second.getByText("Unset")).toBeVisible();
    expect(second.getByLabelText("Text (branch_b) *")).toHaveValue("");

    // 3 optional defaults are collapsed under Optional inputs (3) until expanded
    const optionalDetails = second.getByTestId("stage-optional-inputs");
    expect(optionalDetails).not.toHaveAttribute("open");
    expect(second.getByText("Optional inputs (3)")).toBeVisible();
    fireEvent.click(second.getByText("Optional inputs (3)"));
    expect(optionalDetails).toHaveAttribute("open");

    expect(second.getByText("Empty text")).toBeVisible();
    expect(second.getByLabelText("Text (branch_a)")).toBeDisabled();
    expect(second.getByLabelText("count")).toHaveValue(0);
    expect(second.getByLabelText("enabled")).not.toBeChecked();
    expect(fetchFields).toHaveBeenLastCalledWith(workflowPath, edited.workflow);

    await act(async () => finishFirstRequest([]));
    expect(first.getByRole("alert")).toBeVisible();
    expect(second.getByLabelText("count")).toBeVisible();
  });

  it("renders warning badge on nodes with non-empty warnings", () => {
    const runWithWarnings: RunState = {
      ...mockRunState,
      nodes: {
        ...mockRunState.nodes,
        n1: {
          ...mockRunState.nodes.n1,
          warnings: ["Detected French language (lang=fr)", "Missing header"],
        },
      },
    };
    render(
      <StepperView runState={runWithWarnings} workflowDoc={mockWorkflowDoc} />,
    );

    const badge = screen.getByTestId("node-warnings-badge-n1");
    expect(badge.textContent).toContain("2 warnings");
  });

  it("renders EXTERNAL WRITE badge on nodes whose op declares side_effects === 'write'", () => {
    const writeWorkflowDoc: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Webhook Flow",
        stages: {
          s1: { title: "1. Review", require_approval: true },
          s2: { title: "2. Notify", require_approval: false },
        },
        nodes: {
          prep: { op: "standard_io/demo:Echo", stage: "s1" },
          notify: { op: "standard_io/http:HttpPostJson", stage: "s2" },
        },
      },
    };
    render(
      <StepperView
        runState={null}
        workflowDoc={writeWorkflowDoc}
        opsMap={{
          "standard_io/demo:Echo": {
            id: "standard_io/demo:Echo",
            pack: "standard_io",
            module: "demo",
            name: "Echo",
            kind: "class",
            title: "Echo text",
            category: "Core",
            cacheable: true,
            side_effects: "none",
            description: "",
            inputs: [],
            outputs: [],
            allow_extra_inputs: false,
            source: "demo.py",
            valid: true,
          },
          "standard_io/http:HttpPostJson": {
            id: "standard_io/http:HttpPostJson",
            pack: "standard_io",
            module: "http",
            name: "HttpPostJson",
            kind: "class",
            title: "HTTP POST JSON",
            category: "Core / Network",
            cacheable: false,
            side_effects: "write",
            description: "",
            inputs: [],
            outputs: [],
            allow_extra_inputs: false,
            source: "http.py",
            valid: true,
          },
        }}
      />,
    );

    expect(
      screen.getByTestId("stepper-badge-write-notify").textContent,
    ).toContain("EXTERNAL WRITE");
    expect(screen.queryByTestId("stepper-badge-write-prep")).toBeNull();
  });

  it("hides Preview for binary and >2 MiB text files while showing directory summary, Preview, and Download .zip without fetching", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const wfDoc: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Binary Outputs Flow",
        stages: {
          s1: {
            title: "1. Export",
            require_approval: false,
            outputs: [
              { ref: "$exporter.deck", label: "Slides" },
              { ref: "$exporter.archive", label: "Archive" },
              { ref: "$exporter.blob", label: "Raw Blob" },
              { ref: "$exporter.dir", label: "Output Dir" },
              { ref: "$exporter.huge_dir", label: "Huge Dir" },
              { ref: "$exporter.big_log", label: "Huge Log" },
            ],
          },
        },
        nodes: {
          exporter: { op: "custom/export:ExportAll", stage: "s1" },
        },
      },
    };
    const run: RunState = {
      ...mockRunState,
      status: "SUCCESS",
      stage_gates: {},
      workflow_snapshot: wfDoc.workflow,
      nodes: {
        exporter: {
          node_id: "exporter",
          status: "SUCCESS",
          cache_hit: false,
          attempt: 1,
          warnings: [],
        },
      },
      recorded_ports: [
        {
          node_id: "exporter",
          port: "deck",
          direction: "output",
          status: "produced",
          value: { kind: "file", sha256: "1".repeat(64), filename: "slides.pptx", size_bytes: 1024 },
        },
        {
          node_id: "exporter",
          port: "archive",
          direction: "output",
          status: "produced",
          value: { kind: "file", sha256: "2".repeat(64), filename: "bundle.zip", size_bytes: 2048 },
        },
        {
          node_id: "exporter",
          port: "blob",
          direction: "output",
          status: "produced",
          value: {
            kind: "file",
            sha256: "3".repeat(64),
            filename: "payload.dat",
            media: "application/octet-stream",
            size_bytes: 512,
          },
        },
        {
          node_id: "exporter",
          port: "dir",
          direction: "output",
          status: "produced",
          value: {
            kind: "directory",
            tree_sha256: "4".repeat(64),
            entries: [
              { path: "a.png", sha256: "a".repeat(64), size_bytes: 2048 },
              { path: "b.png", sha256: "b".repeat(64), size_bytes: 1024 },
            ],
          },
        },
        {
          node_id: "exporter",
          port: "huge_dir",
          direction: "output",
          status: "produced",
          value: {
            kind: "directory",
            tree_sha256: "6".repeat(64),
            entries: [
              {
                path: "weights.bin",
                sha256: "c".repeat(64),
                size_bytes: 200 * 1024 * 1024 + 1,
              },
            ],
          },
        },
        {
          node_id: "exporter",
          port: "big_log",
          direction: "output",
          status: "produced",
          value: {
            kind: "file",
            sha256: "5".repeat(64),
            filename: "huge.log",
            media: "text/plain",
            size_bytes: 2 * 1024 * 1024 + 10,
          },
        },
      ],
    };

    render(
      <StepperView
        runState={run}
        workflowDoc={wfDoc}
        onPreviewArtifact={vi.fn()}
      />,
    );

    const stageEl = screen.getByTestId("stage-card-s1");
    expect(stageEl).toHaveAttribute("open");
    const card = within(stageEl);

    expect(fetchSpy).not.toHaveBeenCalled();

    for (const label of ["Slides", "Archive", "Raw Blob", "Huge Log"]) {
      expect(card.queryByRole("button", { name: `Preview ${label}` })).toBeNull();
      const downloadLink = card.getByRole("link", { name: `Download ${label}` });
      expect(downloadLink.getAttribute("href")).toMatch(/\?download=1$/);
    }

    // Normal directory keeps Preview + Download .zip (?download=1)
    expect(card.getByRole("button", { name: "Preview Output Dir" })).toBeVisible();
    const dirDownload = card.getByRole("link", { name: "Download Output Dir" });
    expect(dirDownload.getAttribute("href")).toMatch(/\?download=1$/);
    expect(dirDownload).toHaveAttribute("download", "dir.zip");
    expect(dirDownload).toHaveTextContent("Download .zip");
    expect(card.getByText("2 files · 3 KiB")).toBeVisible();

    // >200 MiB directory keeps Preview enabled while disabling Download .zip
    expect(card.getByRole("button", { name: "Preview Huge Dir" })).toBeVisible();
    const hugeDirDownload = card.getByRole("button", { name: "Download Huge Dir" });
    expect(hugeDirDownload).toBeDisabled();
    expect(hugeDirDownload).toHaveAttribute(
      "title",
      "Directory exceeds 200 MiB .zip download limit",
    );
    expect(card.getByText("1 file · 200 MiB")).toBeVisible();

    expect(card.getByText("slides.pptx")).toBeVisible();
    expect(card.getByText("bundle.zip")).toBeVisible();
    expect(card.getByText("huge.log")).toBeVisible();
    expect(
      card.getByText("File exceeds 2 MiB preview limit."),
    ).toBeVisible();

    fetchSpy.mockRestore();
  });

  it("auto-opens only the frontier stage during run progression, shows output count badges on collapsed stages, and respects manuallyToggled (P2.1)", () => {
    const wf: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Three Stage Flow",
        stages: {
          s1: {
            title: "1. Ingest",
            outputs: [
              { ref: "$n1.a", label: "Doc A" },
              { ref: "$n1.b", label: "Doc B" },
            ],
          },
          s2: { title: "2. Analyze", require_approval: true },
          s3: { title: "3. Publish" },
        },
        nodes: {
          n1: { op: "standard_io/demo:Echo", stage: "s1" },
          n2: { op: "standard_io/demo:Echo", stage: "s2" },
          n3: { op: "standard_io/demo:Echo", stage: "s3" },
        },
      },
    };

    // Draft mode keeps all stages open
    const { unmount } = render(<StepperView runState={null} workflowDoc={wf} />);
    expect(screen.getByTestId("stage-card-s1")).toHaveAttribute("open");
    expect(screen.getByTestId("stage-card-s2")).toHaveAttribute("open");
    expect(screen.getByTestId("stage-card-s3")).toHaveAttribute("open");
    unmount();

    // Step 1: s1 is RUNNING -> s1 open, s2 & s3 closed
    const baseRun: RunState = {
      ...mockRunState,
      status: "RUNNING",
      stage_gates: {},
      workflow_snapshot: wf.workflow,
      nodes: {
        n1: { node_id: "n1", status: "RUNNING", cache_hit: false, attempt: 1, warnings: [] },
        n2: { node_id: "n2", status: "PENDING", cache_hit: false, attempt: 1, warnings: [] },
        n3: { node_id: "n3", status: "PENDING", cache_hit: false, attempt: 1, warnings: [] },
      },
      recorded_ports: [],
    };
    const { rerender } = render(<StepperView runState={baseRun} workflowDoc={wf} />);
    const s1 = screen.getByTestId("stage-card-s1");
    const s2 = screen.getByTestId("stage-card-s2");
    const s3 = screen.getByTestId("stage-card-s3");
    expect(s1).toHaveAttribute("open");
    expect(s2).not.toHaveAttribute("open");
    expect(s3).not.toHaveAttribute("open");

    // Step 2: s1 completes with 2 featured outputs, s2 enters RUNNING -> s1 auto-collapses with "2 outputs", s2 auto-opens
    const s2Running: RunState = {
      ...baseRun,
      nodes: {
        ...baseRun.nodes,
        n1: { ...baseRun.nodes.n1, status: "SUCCESS" },
        n2: { ...baseRun.nodes.n2, status: "RUNNING" },
      },
      recorded_ports: [
        { node_id: "n1", port: "a", direction: "output", status: "produced", value: { kind: "scalar", value: "alpha" } },
        { node_id: "n1", port: "b", direction: "output", status: "produced", value: { kind: "scalar", value: "beta" } },
      ],
    };
    rerender(<StepperView runState={s2Running} workflowDoc={wf} />);
    expect(s1).not.toHaveAttribute("open");
    expect(within(s1).getByText("2 outputs")).toBeVisible();
    expect(s2).toHaveAttribute("open");
    expect(s3).not.toHaveAttribute("open");

    // Step 3: User manually expands s1 (manuallyToggled = true); when s2 completes and s3 runs, s1 stays open!
    fireEvent.click(within(s1).getByRole("heading", { name: "1. Ingest" }));
    expect(s1).toHaveAttribute("open");

    const s3Finished: RunState = {
      ...s2Running,
      status: "SUCCESS",
      nodes: {
        n1: { ...baseRun.nodes.n1, status: "SUCCESS" },
        n2: { ...baseRun.nodes.n2, status: "SUCCESS" },
        n3: { ...baseRun.nodes.n3, status: "SUCCESS" },
      },
    };
    rerender(<StepperView runState={s3Finished} workflowDoc={wf} />);
    expect(s1).toHaveAttribute("open"); // manuallyToggled preserved!
    expect(s2).not.toHaveAttribute("open"); // auto-collapsed when s3 became frontier
    expect(s3).toHaveAttribute("open"); // final completed stage is frontier
  });

  it("renders inline short scalars, recessed multi-line output boxes, compact 22px Preview/Download actions, and clamped/muted SubmittedStageInputs (P2.2, P2.3)", () => {
    const onPreview = vi.fn();
    const longInput = Array.from({ length: 10 }, (_, i) => `input line ${i + 1}: ${"x".repeat(20)}`).join("\n");
    const wf: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Boxed Outputs Flow",
        stages: {
          s1: {
            title: "1. Results",
            inputs: [
              { ref: "$n1.mode", label: "Mode" },
              { ref: "$n1.prompt", label: "Prompt" },
            ],
            outputs: [
              { ref: "$n1.count", label: "Row Count" },
              { ref: "$n1.report", label: "Summary Text" },
            ],
          },
        },
        nodes: {
          n1: { op: "standard_io/demo:Echo", stage: "s1" },
        },
      },
    };
    const run: RunState = {
      ...mockRunState,
      status: "SUCCESS",
      stage_gates: {},
      workflow_snapshot: wf.workflow,
      run_inputs: { "n1.mode": "fast", "n1.prompt": longInput },
      input_sources: { "n1.mode": "default", "n1.prompt": "stage" },
      nodes: {
        n1: { node_id: "n1", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      },
      recorded_ports: [
        { node_id: "n1", port: "count", direction: "output", status: "produced", value: { kind: "scalar", value: 42 } },
        { node_id: "n1", port: "report", direction: "output", status: "produced", value: { kind: "scalar", value: "Line 1\nLine 2\nLine 3" } },
      ],
    };

    render(<StepperView runState={run} workflowDoc={wf} onPreviewArtifact={onPreview} />);
    const card = within(screen.getByTestId("stage-card-s1"));

    // SubmittedStageInputs: default source muted + default pill, multi-line input clamped in box
    const inputsRegion = within(card.getByRole("region", { name: "Inputs" }));
    const modeDd = inputsRegion.getByText("fast").closest("dd")!;
    expect(modeDd.className).toContain("text-[var(--text-secondary)]");
    expect(modeDd).toHaveTextContent("fast · default");
    expect(inputsRegion.getByTestId("submitted-input-box-n1.prompt").className).toContain("max-h-16");

    // Short numeric scalar renders inline in monospace without recessed box
    const scalarSpan = card.getByText("42");
    expect(scalarSpan.className).toContain("font-mono");
    expect(card.queryByTestId("stage-output-box-n1.count")).toBeNull();

    // Multi-line scalar wraps in recessed output box
    const reportBox = card.getByTestId("stage-output-box-n1.report");
    expect(reportBox.className).toContain("max-h-24");
    expect(reportBox).toHaveTextContent(/Line 1/);

    // Compact 22px Preview & Download buttons preserve aria-labels and focus on click
    const previewBtn = card.getByRole("button", { name: "Preview Summary Text" });
    const downloadLink = card.getByRole("link", { name: "Download Summary Text" });
    expect(previewBtn.className).toContain("h-[22px]");
    expect(downloadLink.className).toContain("h-[22px]");
    fireEvent.click(previewBtn);
    expect(onPreview).toHaveBeenCalledTimes(1);
  });

  it("renders preset badges and workspace-relative file presets in SubmittedStageInputs", () => {
    const wf: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Bach Arrangement",
        stages: {
          arrangement: {
            title: "1. Score Arrangement",
            inputs: [
              { ref: "$midi.midi", label: "MIDI File" },
              { ref: "$midi.tempo_bpm", label: "Tempo (BPM)" },
              { ref: "$midi.transpose_semitones", label: "Transpose" },
            ],
          },
        },
        nodes: {
          midi: {
            op: "pedalboard_studio/score:MidiTransform",
            stage: "arrangement",
            inputs: {
              midi: "examples/samples/bwv_846_prelude_c_major.mid",
              tempo_bpm: 84,
            },
          },
        },
      },
    };
    const run: RunState = {
      ...mockRunState,
      status: "SUCCESS",
      stage_gates: {},
      workflow_snapshot: wf.workflow,
      run_inputs: {
        "midi.midi": "examples/samples/bwv_846_prelude_c_major.mid",
        "midi.tempo_bpm": 84,
        "midi.transpose_semitones": 0,
      },
      input_sources: {
        "midi.midi": "preset",
        "midi.tempo_bpm": "preset",
        "midi.transpose_semitones": "default",
      },
      nodes: {
        midi: { node_id: "midi", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      },
      recorded_ports: [
        {
          node_id: "midi",
          port: "midi",
          direction: "input",
          status: "consumed",
          value: { kind: "file", path: "inputs/midi/bwv_846_prelude_c_major.mid", sha256: "a".repeat(64) },
        },
      ],
    };

    render(<StepperView runState={run} workflowDoc={wf} />);
    const card = within(screen.getByTestId("stage-card-arrangement"));
    const inputsRegion = within(card.getByRole("region", { name: "Inputs" }));

    const midiCode = inputsRegion.getByText("bwv_846_prelude_c_major.mid");
    expect(midiCode.tagName).toBe("CODE");
    expect(midiCode).toHaveAttribute("title", "examples/samples/bwv_846_prelude_c_major.mid");
    expect(midiCode.closest("dd")).toHaveTextContent("bwv_846_prelude_c_major.mid · preset");

    const tempoDd = inputsRegion.getByText("84").closest("dd")!;
    expect(tempoDd.className).toContain("text-[var(--text-primary)]");
    expect(tempoDd).toHaveTextContent("84 · preset");

    const transposeDd = inputsRegion.getByText("0").closest("dd")!;
    expect(transposeDd.className).toContain("text-[var(--text-secondary)]");
    expect(transposeDd).toHaveTextContent("0 · default");
  });
});

describe("operation progress in the Stepper", () => {
  const now = () => Date.now() / 1000;
  const bar = (patch: Partial<NodeProgress> = {}): NodeProgress => ({
    desc: "Reviewing videos", n: 120, total: 400, unit: "it", postfix: "",
    started_at: now() - 840, updated_at: now(), ...patch,
  });
  const view = (node: Partial<NodeRunState>) => {
    const run: RunState = {
      ...mockRunState,
      stage_gates: {},
      nodes: { ...mockRunState.nodes, branch_a: { ...mockRunState.nodes!.branch_a, ...node } },
    };
    return <StepperView runState={run} workflowDoc={mockWorkflowDoc} />;
  };

  it("shows a bar, label, count and elapsed time for a known total", () => {
    const { container } = render(view({ progress: bar({ postfix: "loss=0.1" }) }));
    const element = screen.getByRole("progressbar", { name: "Reviewing videos" });
    expect(element).toHaveAttribute("aria-valuenow", "120");
    expect(element).toHaveAttribute("aria-valuemax", "400");
    expect(element.firstElementChild).toHaveStyle({ width: "30%" });
    const row = container.querySelector(".op-progress")!;
    expect(row).toHaveTextContent("120/400");
    expect(row).toHaveTextContent("loss=0.1");
    expect(row).toHaveTextContent("14m elapsed");
    expect(row).not.toHaveTextContent("%");
    expect(row).not.toHaveTextContent("last update");
    // The row can be a button, so it holds only inline elements.
    expect(row.closest(".list-row")!.querySelector("div")).toBeNull();
  });

  it("shows a spinner and no bar or percentage for an unknown total", () => {
    const { container } = render(view({ progress: bar({ total: null }) }));
    const element = screen.getByRole("progressbar", { name: "Reviewing videos" });
    expect(element).not.toHaveAttribute("aria-valuenow");
    const row = container.querySelector(".op-progress")!;
    expect(row).toHaveTextContent("120 it");
    expect(row).toHaveTextContent("14m elapsed");
    expect(row).not.toHaveTextContent("%");
    expect(row.querySelector(".op-progress-track")).toBeNull();
    expect(row.querySelector("svg")).not.toBeNull();
  });

  it("shows nothing when the operation reports no progress", () => {
    const { container } = render(view({ progress: null }));
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(container.querySelector(".op-progress")).toBeNull();
  });

  it("says when the last update is old", () => {
    const { container } = render(view({ progress: bar({ updated_at: now() - 185 }) }));
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(container.querySelector(".op-progress")).toHaveTextContent("last update 3m ago");
    expect(container).not.toHaveTextContent("stalled");
  });

  it.each(["FAILED", "CANCELED"] as const)("keeps the bar where it stopped after %s", status => {
    const { container } = render(view({ status, progress: bar({ n: 143, updated_at: now() - 600 }) }));
    const element = screen.getByRole("progressbar");
    expect(element.firstElementChild).toHaveStyle({ width: "35.75%" });
    const row = container.querySelector(".op-progress")!;
    expect(row).toHaveTextContent("Stopped at 143/400");
    expect(row).not.toHaveTextContent("elapsed");
    expect(row).not.toHaveTextContent("last update");
    expect(row.classList.contains("failed")).toBe(status === "FAILED");
  });

  it.each(["PENDING", "BUILDING_ENVIRONMENT", "WAITING_FOR_USER", "SUCCESS", "BLOCKED"] as const)(
    "shows no bar for %s", status => {
      render(view({ status, progress: bar() }));
      expect(screen.queryByRole("progressbar")).toBeNull();
    });

  it("shows no bar for a cache hit", () => {
    render(view({ cache_hit: true, progress: bar() }));
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("counts elapsed time with one timer that runs only while something runs", () => {
    vi.useFakeTimers();
    try {
      const interval = vi.spyOn(window, "setInterval");
      const clear = vi.spyOn(window, "clearInterval");
      const running = bar({ started_at: now() - 5 });
      const run: RunState = {
        ...mockRunState,
        stage_gates: {},
        nodes: {
          branch_a: { ...mockRunState.nodes!.branch_a, progress: running },
          branch_b: { ...mockRunState.nodes!.branch_b, status: "RUNNING", progress: running },
        },
      };
      const { container, rerender } = render(<StepperView runState={run} workflowDoc={mockWorkflowDoc} />);
      expect(interval).toHaveBeenCalledTimes(1);
      act(() => { vi.advanceTimersByTime(3000); });
      expect(container.querySelector(".op-progress")).toHaveTextContent("8s elapsed");
      rerender(view({ status: "FAILED", progress: running }));
      expect(clear).toHaveBeenCalledTimes(1);
      expect(interval).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("saved item count in the Stepper", () => {
  const view = (node: Partial<NodeRunState>) => {
    const run: RunState = {
      ...mockRunState,
      stage_gates: {},
      nodes: { ...mockRunState.nodes, branch_a: { ...mockRunState.nodes!.branch_a, ...node } },
    };
    return <StepperView runState={run} workflowDoc={mockWorkflowDoc} />;
  };
  const bar: NodeProgress = {
    desc: "Reviewing videos", n: 120, total: 400, unit: "it", postfix: "", started_at: 1, updated_at: 2,
  };

  it.each(["FAILED", "CANCELED"] as const)("shows the count of a %s operation", status => {
    render(view({ status, saved_items: { done: 100, total: 400 } }));
    expect(screen.getByText("100 of 400 done")).toBeInTheDocument();
  });

  it("leaves out an unknown total", () => {
    render(view({ status: "FAILED", saved_items: { done: 100, total: null } }));
    expect(screen.getByText("100 done")).toBeInTheDocument();
  });

  it("does not repeat the count when a progress bar is shown", () => {
    render(view({ status: "FAILED", progress: bar, saved_items: { done: 100, total: 400 } }));
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.queryByText("100 of 400 done")).toBeNull();
  });

  it.each(["RUNNING", "SUCCESS", "PENDING"] as const)("shows no count while %s", status => {
    render(view({ status, saved_items: { done: 100, total: 400 } }));
    expect(screen.queryByText("100 of 400 done")).toBeNull();
  });

  it("shows no count for an operation without saved items", () => {
    const { container } = render(view({ status: "FAILED", saved_items: null }));
    expect(container.querySelector(".op-progress")).toBeNull();
  });
});
