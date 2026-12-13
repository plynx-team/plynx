import { renderWithTheme as render } from "../test/renderWithTheme";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { CheckpointState, DecisionOccurrence, OpEntry, RunState, Workflow } from "../api/types.gen";
import * as client from "../api/client";
import { createInitialRunState } from "../api/reducer";
import { OperationReset } from "./OperationReset";
import { RunInspector } from "./RunInspector";
import { getOpenNodeCheckpoints } from "./runStages";

beforeAll(() => {
  if (typeof window.ResizeObserver === "undefined") {
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    window.ResizeObserver =
      MockResizeObserver as unknown as typeof ResizeObserver;
  }
  if (typeof window.DOMMatrixReadOnly === "undefined") {
    class MockDOMMatrixReadOnly {
      m22 = 1;
    }
    window.DOMMatrixReadOnly =
      MockDOMMatrixReadOnly as unknown as typeof DOMMatrixReadOnly;
  }
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const OPS: Array<OpEntry> = [
  {
    id: "standard_io/demo:Echo",
    pack: "standard_io",
    module: "demo",
    name: "Echo",
    kind: "class",
    title: "Echo",
    category: "Demo",
    cacheable: true,
    side_effects: "none",
    description: "",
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
];

const OPS_MAP: Record<string, OpEntry> = {
  "standard_io/demo:Echo": OPS[0],
};

describe("RunInspector (R4.2 snapshot fidelity)", () => {
  it("renders the run's true workflow_snapshot rather than the modified live editor workflow", () => {
    const olderSnapshot: Workflow = {
      version: 1,
      name: "Older Snapshot",
      stages: { main: { title: "Main", require_approval: false } },
      nodes: {
        legacy_node: {
          op: "standard_io/demo:Echo",
          title: "Legacy Snapshot Node",
          stage: "main",
          inputs: { text: "from snapshot" },
        },
      },
    };

    const currentEditorWorkflow: Workflow = {
      version: 1,
      name: "Current Editor",
      stages: { main: { title: "Main", require_approval: false } },
      nodes: {
        brand_new_editor_node: {
          op: "standard_io/demo:Echo",
          title: "Brand New Editor Node",
          stage: "main",
          inputs: { text: "editor only" },
        },
      },
    };

    const runState: RunState = {
      id: "run-old-1",
      workflow_path: "workflows/demo.yaml",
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
      nodes: {
        legacy_node: {
          node_id: "legacy_node",
          status: "RUNNING",
          cache_hit: false,
          attempt: 1,
        warnings: [],
        },
      },
      checkpoints: [],
      stage_gates: {},
      workflow_snapshot: olderSnapshot,
    };

    render(
      <RunInspector
        runState={runState}
        viewMode="stepper"
        ops={OPS}
        opsMap={OPS_MAP}
        editorWorkflow={currentEditorWorkflow}
        onSelectNode={vi.fn()}
        onPreviewArtifact={vi.fn()}
      />,
    );

    // Snapshot node is rendered and progress is computed from snapshot nodes only (0 of 1, not inflated by editor-only nodes)
    expect(screen.getByText("legacy_node")).toBeInTheDocument();
    expect(screen.getByText(/Legacy Snapshot Node/)).toBeInTheDocument();
    expect(screen.getByText("0 of 1 nodes completed (0%)")).toBeInTheDocument();
    expect(screen.queryByText("brand_new_editor_node")).not.toBeInTheDocument();
    expect(screen.queryByText(/Brand New Editor Node/)).not.toBeInTheDocument();
  });
});

describe("Shared stage inspection", () => {
  const workflow: Workflow = {
    version: 1,
    nodes: {
      first: { op: OPS[0].id },
      second: { op: OPS[0].id },
    },
  };
  const question = (id: string, prompt: string) => ({
    id, question: prompt, header: "", options: ["yes", "no"], multi_select: false, allow_freeform: false,
  });
  const first: CheckpointState = {
    node_id: "first", checkpoint_id: "cp_0", occurrence_id: "first.cp_0",
    question: "First request?", questions: [question("default", "First request?")],
    allow_freeform: false, created_at: 20,
  };
  const second: CheckpointState = {
    ...first, node_id: "second", occurrence_id: "second.cp_0",
    question: "", questions: [question("one", "First batch question?"), question("two", "Second batch question?")],
    created_at: 10,
  };
  const decisions: DecisionOccurrence[] = [first, second].map((cp, index) => ({
    sequence: index + 1, occurrence_id: cp.occurrence_id!, kind: "checkpoint", node_id: cp.node_id,
    stage_id: "main", label: cp.question, fields: [], questions: cp.questions,
    answer: null, input_sources: {}, created_at: cp.created_at, outcome: "open", historical_detail: "recorded",
  }));
  const run: RunState = {
    ...createInitialRunState("parallel-run"), status: "WAITING_FOR_USER", workflow_snapshot: workflow,
    checkpoints: [second, first], decisions,
  };
  const props = { ops: OPS, opsMap: OPS_MAP, onSelectNode: vi.fn(), onPreviewArtifact: vi.fn() };

  it("shows durable arrival order, preserves independent drafts, and submits a batch as one answer", async () => {
    const submit = vi.spyOn(client, "answerCheckpoint").mockResolvedValue(undefined);
    const { rerender } = render(<RunInspector {...props} runState={run} viewMode="stepper" />);
    const cards = () => screen.getAllByTestId("checkpoint-card-cp_0");
    expect(cards()[0]).toHaveTextContent("First request?");
    expect(cards()[1]).toHaveTextContent("First batch question?");
    const yes = (index: number) => within(cards()[index]).getAllByRole("radio", { name: "yes" });
    fireEvent.click(yes(0)[0]);
    fireEvent.click(yes(1)[0]);
    expect(yes(0)[0]).toBeChecked();
    const submitBatch = () => within(cards()[1]).getByRole("button", { name: "Submit Answers" });
    expect(submitBatch()).toBeDisabled();

    rerender(<RunInspector {...props} runState={run} viewMode="graph" />);
    expect(screen.getByRole("complementary", { name: "Stage properties" })).toContainElement(cards()[0]);
    expect(cards()).toHaveLength(2);
    expect(yes(0)[0]).toBeChecked();
    expect(yes(1)[0]).toBeChecked();

    rerender(<RunInspector {...props} runState={run} viewMode="graph" selectedNodeId="second" />);
    expect(screen.getByTestId("node-inspector")).toContainElement(cards()[0]);
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveTextContent("First batch question?");
    expect(yes(0)[0]).toBeChecked();
    fireEvent.click(within(cards()[0]).getAllByRole("radio", { name: "no" })[1]);
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Submit Answers" }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith(
      run.id, "second", "cp_0", { one: "yes", two: "no" }, "second.cp_0",
    ));

    rerender(<RunInspector {...props} runState={{
      ...run, checkpoints: [first],
      decisions: [decisions[0], { ...decisions[1], outcome: "answered", answer: { one: "yes", two: "no" } }],
    }} viewMode="stepper" />);
    expect(yes(0)[0]).toBeChecked();
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Submit Answers" }));
    await waitFor(() => expect(submit).toHaveBeenNthCalledWith(2, run.id, "first", "cp_0", "yes", "first.cp_0"));
    fireEvent.click(screen.getByText("Technical details"));
    const history = screen.getByRole("region", { name: "Activity" });
    expect(within(history).getByText("First batch question?")).toBeVisible();
    expect(within(history).getByText("Second batch question?")).toBeVisible();
  });

  it("preserves line breaks in saved batch questions and answers", () => {
    const prompt = "Choose the repair.\nReview the evidence first.";
    const choice = "Keep the source.\nAdd an adapter.";
    const resolved: DecisionOccurrence = {
      ...decisions[1],
      outcome: "answered",
      questions: [{ ...question("one", prompt), multi_select: true, options: [choice, "Run again"] }],
      answer: { one: [choice, "Run again"] },
    };
    render(<RunInspector {...props} runState={{
      ...run, checkpoints: [first], decisions: [decisions[0], resolved],
    }} viewMode="stepper" />);
    fireEvent.click(screen.getByText("Technical details"));
    const history = within(screen.getByRole("region", { name: "Activity" }));
    const savedQuestion = history.getByRole("term");
    const savedAnswer = history.getByRole("definition");
    expect(savedQuestion).toHaveClass("whitespace-pre-wrap");
    expect(savedQuestion.textContent).toBe(prompt);
    expect(savedAnswer).toHaveClass("whitespace-pre-wrap");
    expect(savedAnswer.textContent).toBe(`${choice}, Run again`);
  });

  it("shows cleaned-up featured artifacts without controls and lists other recorded outputs", () => {
    const savedWorkflow: Workflow = {
      ...workflow,
      stages: { main: { title: "Saved title", require_approval: false, outputs: [{ ref: "$first.file", label: "Saved artifact" }] } },
    };
    const finished: RunState = {
      ...run, status: "SUCCESS", workflow_snapshot: savedWorkflow, checkpoints: [], decisions: [],
      recorded_ports: [
        { node_id: "first", port: "file", direction: "output", status: "cleaned_up", value: { kind: "file", sha256: "digest" } },
        { node_id: "second", port: "text", direction: "output", status: "produced", value: { kind: "scalar", value: "Other output" } },
      ],
    };
    const { rerender } = render(<RunInspector {...props} runState={finished} viewMode="stepper" editorWorkflow={workflow} />);
    for (const mode of ["stepper", "graph"] as const) {
      rerender(<RunInspector {...props} runState={finished} viewMode={mode} editorWorkflow={workflow} />);
      const stage = within(screen.getByTestId("stage-run-content-main"));
      expect(stage.getByText("Saved artifact")).toBeVisible();
      expect(stage.getByText(/cleaned up.*digest/)).toBeVisible();
      expect(stage.queryByRole("button", { name: "Preview Saved artifact" })).toBeNull();
      expect(stage.queryByRole("link", { name: "Download Saved artifact" })).toBeNull();
      fireEvent.click(stage.getByText("View all outputs"));
      expect(stage.getByRole("link", { name: "Download second.text" })).toHaveAttribute("download", "second-text.json");
      expect(stage.getByText("Other output")).toBeVisible();
    }
  });

  it("shows retained prior answers alongside superseded decisions", () => {
    const superseded: DecisionOccurrence = {
      ...decisions[0],
      outcome: "superseded",
      answer: "yes",
    };
    render(<RunInspector {...props} runState={{
      ...run, checkpoints: [], decisions: [superseded],
    }} viewMode="stepper" />);
    fireEvent.click(screen.getByText("Technical details"));
    const history = within(screen.getByRole("region", { name: "Activity" }));
    expect(history.getByText("superseded")).toBeVisible();
    expect(history.getByText("yes")).toBeVisible();
  });

  it("retains stale-preview error alert in OperationReset after run state updates", async () => {
    const idleRun: RunState = {
      ...run,
      status: "SUCCESS",
      nodes: { first: { node_id: "first", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] } },
      checkpoints: [],
      decisions: [],
    };
    const updatedRun: RunState = {
      ...idleRun,
      status: "PENDING",
      decisions: [{
        sequence: 1,
        occurrence_id: "new-reset",
        kind: "node_reset",
        reset: { roots: ["first"], affected_nodes: ["first"], external_writes: [], cleared_inputs: {} },
        fields: [],
        questions: [],
        answer: null,
        input_sources: {},
        created_at: 30,
        outcome: "applied",
        historical_detail: "recorded",
      }],
    };
    vi.spyOn(client, "previewReset").mockResolvedValue({
      run_id: idleRun.id,
      roots: ["first"],
      downstream_nodes: [],
      validators: [],
      stage_input_fields: {},
      stage_approvals: [],
      external_writes: [],
      plan_id: "stale-plan",
    });
    vi.spyOn(client, "applyReset").mockRejectedValue(new Error("Reset plan changed; preview the run again"));
    vi.spyOn(client, "fetchRunState").mockResolvedValue(updatedRun);

    let current = idleRun;
    const { rerender } = render(
      <OperationReset run={current} nodeId="first" onRunUpdated={next => {
        current = next;
        rerender(<OperationReset run={current} nodeId="first" onRunUpdated={() => {}} />);
      }} />,
    );
    // jsdom lacks HTMLDialogElement.showModal by default
    HTMLDialogElement.prototype.showModal ??= function showModal() { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close ??= function close() { this.removeAttribute("open"); };

    fireEvent.click(screen.getByRole("button", { name: "Reset Operation" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Confirm reset" })).toBeVisible());
    fireEvent.click(screen.getByRole("button", { name: "Confirm reset" }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Reset plan changed; preview the run again");
    });
  });

  it("keeps open forms visible on PENDING runs and shows reset and duplication decisions in Stage Activity", () => {
    const pendingWithHistory: RunState = {
      ...run,
      status: "PENDING",
      decisions: [
        {
          sequence: 1,
          occurrence_id: "dup-1",
          kind: "duplicated_from",
          label: "Duplicated from 20261212_180000_parent",
          fields: [],
          questions: [],
          answer: null,
          input_sources: {},
          created_at: 1,
          decided_at: 1,
          outcome: "applied",
          historical_detail: "recorded",
        },
        {
          sequence: 2,
          occurrence_id: "reset-1",
          kind: "node_reset",
          reset: {
            roots: ["first"],
            affected_nodes: ["first", "second"],
            external_writes: [],
            cleared_inputs: {},
          },
          fields: [],
          questions: [],
          answer: null,
          input_sources: {},
          created_at: 2,
          decided_at: 2,
          outcome: "applied",
          historical_detail: "recorded",
        },
        ...decisions,
      ],
    };

    render(<RunInspector {...props} runState={pendingWithHistory} viewMode="stepper" />);
    // Open checkpoints on PENDING run stay visible under Needs your attention.
    const cards = screen.getAllByTestId("checkpoint-card-cp_0");
    expect(cards).toHaveLength(2);
    expect(cards[0]).toBeVisible();

    fireEvent.click(screen.getByText("Technical details"));
    const history = within(screen.getByRole("region", { name: "Activity" }));
    expect(history.getByText("Run duplicated")).toBeVisible();
    expect(history.getByText("20261212_180000_parent")).toBeVisible();
    expect(history.getByText("Operations reset")).toBeVisible();
    expect(history.getByText("Roots: first")).toBeVisible();
    expect(history.getByText("Affected: first, second")).toBeVisible();
  });
});

describe("Graph run inspection operation-scoped PropertiesBar (FEAT-UI-15)", () => {
  const multiOutOp: OpEntry = {
    id: "standard_io/demo:MultiOut",
    pack: "standard_io",
    module: "demo",
    name: "MultiOut",
    kind: "class",
    title: "Multi Output",
    category: "Demo",
    cacheable: true,
    side_effects: "none",
    description: "Produces three outputs in declared port order.",
    inputs: [
      {
        name: "first_in",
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
        name: "second_in",
        type: "int",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: 5,
      },
    ],
    outputs: [
      { name: "alpha", type: "str", media: null },
      { name: "beta", type: "str", media: null },
      { name: "gamma", type: "str", media: null },
    ],
    allow_extra_inputs: false,
    source: "demo.py",
    valid: true,
    error: null,
  };

  const graphOps: OpEntry[] = [...OPS, multiOutOp];
  const graphOpsMap: Record<string, OpEntry> = {
    ...OPS_MAP,
    [multiOutOp.id]: multiOutOp,
  };

  const stagedWorkflow: Workflow = {
    version: 1,
    name: "Two Stage Graph",
    stages: {
      prep: {
        title: "Preparation",
        require_approval: true,
        outputs: [{ ref: "$node_a.alpha", label: "Prep Alpha" }],
      },
      finish: {
        title: "Finish",
        require_approval: true,
        outputs: [{ ref: "$node_c.text", label: "Final Result" }],
        validator: {
          op: "standard_io/agent:StageSupervisor",
          mode: "on_failure",
          allow_graph_edits: "confirm",
        },
      },
    },
    nodes: {
      node_a: { op: multiOutOp.id, title: "Node A", stage: "prep", inputs: { first_in: "hello" } },
      node_b: { op: OPS[0].id, title: "Node B", stage: "prep", inputs: { text: "done" } },
      node_c: { op: OPS[0].id, title: "Node C", stage: "finish", inputs: { text: "$node_a.alpha" } },
    },
  };

  const baseStagedRun: RunState = {
    ...createInitialRunState("graph-scoped-run"),
    status: "WAITING_FOR_USER",
    workflow_snapshot: stagedWorkflow,
    nodes: {
      node_a: { node_id: "node_a", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      node_b: { node_id: "node_b", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      node_c: { node_id: "node_c", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
    },
    stage_gates: {
      prep: {
        stage_id: "prep",
        kind: "approval",
        occurrence_id: "prep.approval.1",
        status: "APPROVED",
        fields: [],
        created_at: 10,
      },
      finish: {
        stage_id: "finish",
        kind: "approval",
        occurrence_id: "finish.approval.1",
        status: "WAITING",
        fields: [],
        created_at: 20,
      },
    },
    recorded_ports: [
      { node_id: "node_a", port: "alpha", direction: "output", status: "produced", value: { kind: "scalar", value: "A-alpha" } },
      { node_id: "node_a", port: "beta", direction: "output", status: "produced", value: { kind: "scalar", value: "A-beta" } },
      { node_id: "node_a", port: "gamma", direction: "output", status: "produced", value: { kind: "scalar", value: "A-gamma" } },
      { node_id: "node_c", port: "text", direction: "output", status: "produced", value: { kind: "scalar", value: "C-final" } },
    ],
  };

  const baseProps = {
    ops: graphOps,
    opsMap: graphOpsMap,
    onSelectNode: vi.fn(),
    onPreviewArtifact: vi.fn(),
  };

  it("1. shows activeStage featured outputs and Technical details op list when nothing is selected", () => {
    render(<RunInspector {...baseProps} runState={baseStagedRun} viewMode="graph" />);
    const stageAside = screen.getByRole("complementary", { name: "Stage properties" });
    expect(within(stageAside).getByLabelText("Stage")).toHaveValue("finish");
    expect(within(stageAside).getByText("Final Result")).toBeVisible();
    expect(within(stageAside).queryByText("Prep Alpha")).toBeNull();
    const technicalSummary = within(stageAside).getByText("Technical details");
    fireEvent.click(technicalSummary);
    expect(within(stageAside).getByRole("button", { name: "Node C" })).toBeVisible();
    expect(within(stageAside).getByRole("button", { name: "Stage validator" })).toBeVisible();
  });

  it("2. shows the selected stage's featured outputs when a stage is selected", () => {
    render(<RunInspector {...baseProps} runState={baseStagedRun} viewMode="graph" />);
    const stageAside = screen.getByRole("complementary", { name: "Stage properties" });
    fireEvent.change(within(stageAside).getByLabelText("Stage"), { target: { value: "prep" } });
    expect(within(stageAside).getByLabelText("Stage")).toHaveValue("prep");
    expect(within(stageAside).getByText("Prep Alpha")).toBeVisible();
    expect(within(stageAside).queryByText("Final Result")).toBeNull();
  });

  it("3. renders only the selected operation's properties in Graph port order without stage panel or Technical details wrapper", () => {
    const runWithPrepGate: RunState = {
      ...baseStagedRun,
      stage_gates: {
        prep: {
          stage_id: "prep",
          kind: "approval",
          occurrence_id: "prep.approval.2",
          status: "WAITING",
          fields: [],
          created_at: 15,
        },
      },
    };
    render(<RunInspector {...baseProps} runState={runWithPrepGate} viewMode="graph" selectedNodeId="node_a" />);
    expect(screen.queryByRole("complementary", { name: "Stage properties" })).toBeNull();
    expect(screen.queryByTestId("stage-run-content-prep")).toBeNull();
    expect(screen.queryByTestId("stage-approval-card-prep")).toBeNull();
    const inspector = screen.getByTestId("node-inspector");
    expect(within(inspector).queryByText("Prep Alpha")).toBeNull();
    expect(within(inspector).queryByText("Technical details")).toBeNull();
    expect(inspector.querySelector("details")).toBeNull();
    expect(within(inspector).getByTestId("inspector-node-stage")).toBeDisabled();

    const nodeHeader = within(inspector).getByText("Node", { exact: true });
    const descHeader = within(inspector).getByText("Description", { exact: true });
    const inputsHeader = within(inspector).getByText("Parameters (2)", { exact: true });
    const outputsHeader = within(inspector).getByText("Outputs (3)", { exact: true });
    expect(nodeHeader.compareDocumentPosition(descHeader) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(descHeader.compareDocumentPosition(inputsHeader) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(inputsHeader.compareDocumentPosition(outputsHeader) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(within(inspector).getByTestId("inspector-markdown-description")).toHaveTextContent(
      "Produces three outputs in declared port order.",
    );
    const outputRows = Array.from(inspector.querySelectorAll('[data-testid^="inspector-output-"]'))
      .map(el => el.getAttribute("data-testid"));
    expect(outputRows).toEqual([
      "inspector-output-alpha",
      "inspector-output-beta",
      "inspector-output-gamma",
    ]);
  });

  it("4. scopes checkpoints to the selected node, supports validator repair approvals, and hides cards on canceled runs", () => {
    const nodeACheckpoint: CheckpointState = {
      node_id: "node_a",
      checkpoint_id: "cp_0",
      occurrence_id: "node_a.cp_0",
      question: "Approve node A choice?",
      questions: [{
        id: "default",
        question: "Approve node A choice?",
        header: "",
        options: ["ok", "skip"],
        multi_select: false,
        allow_freeform: false,
      }],
      allow_freeform: false,
      answer: null,
      answered_at: null,
      created_at: 30,
    };
    const validatorCheckpoint: CheckpointState = {
      node_id: "__stage_validator__finish",
      checkpoint_id: "cp_patch",
      occurrence_id: "__stage_validator__finish.cp_patch",
      question: "Apply repair patch?",
      questions: [],
      allow_freeform: false,
      answer: null,
      answered_at: null,
      created_at: 35,
      graph_patch: {
        reason: "Retry with fallback node.",
        add_nodes: { retry_c: { op: OPS[0].id, inputs: { text: "fixed" } } },
        rewire_inputs: {},
        retarget_stage_outputs: [],
      },
    };
    const waitingRun: RunState = {
      ...baseStagedRun,
      status: "WAITING_FOR_USER",
      nodes: {
        ...baseStagedRun.nodes,
        node_a: { node_id: "node_a", status: "WAITING_FOR_USER", cache_hit: false, attempt: 1, warnings: [] },
        node_b: { node_id: "node_b", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
        __stage_validator__finish: {
          node_id: "__stage_validator__finish",
          status: "WAITING_FOR_USER",
          cache_hit: false,
          attempt: 1,
          warnings: [],
        },
      },
      checkpoints: [nodeACheckpoint, validatorCheckpoint],
      decisions: [
        {
          sequence: 1,
          occurrence_id: "node_a.cp_0",
          kind: "checkpoint",
          node_id: "node_a",
          stage_id: "prep",
          label: "Approve node A choice?",
          fields: [],
          questions: nodeACheckpoint.questions,
          answer: null,
          input_sources: {},
          created_at: 30,
          outcome: "open",
          historical_detail: "recorded",
        },
        {
          sequence: 2,
          occurrence_id: "__stage_validator__finish.cp_patch",
          kind: "checkpoint",
          node_id: "__stage_validator__finish",
          stage_id: "finish",
          label: "Apply repair patch?",
          fields: [],
          questions: [],
          answer: null,
          input_sources: {},
          created_at: 35,
          outcome: "open",
          historical_detail: "recorded",
        },
      ],
    };

    const { rerender } = render(
      <RunInspector {...baseProps} runState={waitingRun} viewMode="graph" selectedNodeId="node_a" />,
    );
    const inspectorA = screen.getByTestId("node-inspector");
    expect(within(inspectorA).getByTestId("inspector-node-checkpoints")).toBeVisible();
    expect(within(inspectorA).getByTestId("checkpoint-card-cp_0")).toHaveTextContent("Approve node A choice?");
    expect(within(inspectorA).queryByTestId("checkpoint-card-cp_patch")).toBeNull();

    // Parallel completed node B has no open checkpoints -> no Needs your attention section.
    rerender(<RunInspector {...baseProps} runState={waitingRun} viewMode="graph" selectedNodeId="node_b" />);
    const inspectorB = screen.getByTestId("node-inspector");
    expect(within(inspectorB).queryByTestId("inspector-node-checkpoints")).toBeNull();
    expect(within(inspectorB).queryByText("Needs your attention")).toBeNull();
    expect(within(inspectorB).queryByTestId("checkpoint-card-cp_0")).toBeNull();

    // Validator node shows its own graph_patch repair approval CheckpointCard.
    rerender(
      <RunInspector {...baseProps} runState={waitingRun} viewMode="graph" selectedNodeId="__stage_validator__finish" />,
    );
    const inspectorVal = screen.getByTestId("node-inspector");
    expect(within(inspectorVal).getByTestId("checkpoint-card-cp_patch")).toHaveTextContent("Retry with fallback node.");
    expect(within(inspectorVal).queryByTestId("checkpoint-card-cp_0")).toBeNull();

    // CANCELED run with unanswered checkpoint row -> selecting node A shows NO editable CheckpointCard.
    const canceledRun: RunState = {
      ...waitingRun,
      status: "CANCELED",
      decisions: waitingRun.decisions.map(d => ({ ...d, outcome: "canceled" })),
    };
    rerender(<RunInspector {...baseProps} runState={canceledRun} viewMode="graph" selectedNodeId="node_a" />);
    const inspectorCanceled = screen.getByTestId("node-inspector");
    expect(within(inspectorCanceled).queryByTestId("inspector-node-checkpoints")).toBeNull();
    expect(within(inspectorCanceled).queryByTestId("checkpoint-card-cp_0")).toBeNull();

    // Direct helper checks for cancel_requested, empty string answer with answered_at, and superseded outcome.
    expect(getOpenNodeCheckpoints({ ...waitingRun, cancel_requested: true }, "node_a")).toEqual([]);
    expect(
      getOpenNodeCheckpoints(
        {
          ...waitingRun,
          checkpoints: [{ ...nodeACheckpoint, answer: "", answered_at: 40 }],
        },
        "node_a",
      ),
    ).toEqual([]);
    expect(
      getOpenNodeCheckpoints(
        {
          ...waitingRun,
          decisions: [{ ...waitingRun.decisions[0], outcome: "superseded" }],
        },
        "node_a",
      ),
    ).toEqual([]);
  });

  it("5. returns PropertiesBar to activeStage on node deselection and leaves Stepper view unchanged", () => {
    vi.spyOn(client, "subscribeRunEvents").mockReturnValue(() => {});
    vi.spyOn(client, "fetchNodeLogs").mockResolvedValue({ lines: [], offset: 0 });
    vi.spyOn(client, "fetchNodeCombinedLogs").mockResolvedValue({
      entries: [],
      next_seq: 0,
      ordered: true,
    });
    const onSelectNode = vi.fn();
    const { rerender } = render(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={baseStagedRun} viewMode="graph" />,
    );

    // Select stage "prep", then click an operation in its Technical details list.
    const stageAside = screen.getByRole("complementary", { name: "Stage properties" });
    fireEvent.change(within(stageAside).getByLabelText("Stage"), { target: { value: "prep" } });
    expect(within(stageAside).getByText("Prep Alpha")).toBeVisible();
    fireEvent.click(within(stageAside).getByText("Technical details"));
    fireEvent.click(within(stageAside).getByRole("button", { name: "Node A" }));
    expect(onSelectNode).toHaveBeenLastCalledWith("node_a");

    // Render with node_a selected, then deselect -> returns to activeStage ("finish").
    rerender(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={baseStagedRun} viewMode="graph" selectedNodeId="node_a" />,
    );
    expect(screen.getByTestId("node-inspector")).toBeVisible();
    rerender(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={baseStagedRun} viewMode="graph" selectedNodeId={undefined} />,
    );
    const returnedAside = screen.getByRole("complementary", { name: "Stage properties" });
    expect(within(returnedAside).getByLabelText("Stage")).toHaveValue("finish");
    expect(within(returnedAside).getByText("Final Result")).toBeVisible();

    // Stepper view remains unchanged: StageCard keeps its own checkpoint/approval UI and NodeInspector stays tabbed without duplicating checkpoints.
    const checkpointRun: RunState = {
      ...baseStagedRun,
      checkpoints: [{
        node_id: "node_a",
        checkpoint_id: "cp_0",
        occurrence_id: "node_a.cp_0",
        question: "Stepper question?",
        questions: [{
          id: "default",
          question: "Stepper question?",
          header: "",
          options: ["yes", "no"],
          multi_select: false,
          allow_freeform: false,
        }],
        allow_freeform: false,
        answer: null,
        answered_at: null,
        created_at: 25,
      }],
    };
    rerender(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={checkpointRun} viewMode="stepper" selectedNodeId="node_a" />,
    );
    expect(screen.getByTestId("stage-card-prep")).toContainElement(screen.getByTestId("checkpoint-card-cp_0"));
    expect(screen.getAllByTestId("checkpoint-card-cp_0")).toHaveLength(1);
    const stepperInspector = screen.getByTestId("node-inspector");
    expect(within(stepperInspector).queryByTestId("inspector-node-checkpoints")).toBeNull();
    expect(within(stepperInspector).getByRole("button", { name: "Inputs" })).toBeVisible();
    expect(within(stepperInspector).getByRole("button", { name: "Outputs" })).toBeVisible();
  });

  it("opens LogsPanel on All by default for failed nodes (FEAT-UI-14)", async () => {
    vi.spyOn(client, "subscribeRunEvents").mockReturnValue(() => {});
    vi.spyOn(client, "fetchNodeLogs").mockResolvedValue({ lines: [], offset: 0 });
    vi.spyOn(client, "fetchNodeCombinedLogs").mockResolvedValue({
      entries: [
        { seq: 1, ts: 1000, source: "stdout", text: "preparing..." },
        { seq: 2, ts: 1001, source: "stderr", text: "RuntimeError: boom" },
      ],
      next_seq: 2,
      ordered: true,
    });

    const failedRun: RunState = {
      ...baseStagedRun,
      status: "FAILED",
      nodes: {
        ...baseStagedRun.nodes,
        node_c: {
          node_id: "node_c",
          status: "FAILED",
          cache_hit: false,
          attempt: 1,
          error: "RuntimeError: boom",
          warnings: [],
        },
      },
      stage_gates: {},
    };

    let selected: string | undefined;
    const onSelectNode = vi.fn((nid: string | undefined) => {
      selected = nid;
    });
    const { rerender } = render(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={failedRun} viewMode="graph" selectedNodeId={selected} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "View failure logs" }));
    expect(onSelectNode).toHaveBeenCalledWith("node_c");
    rerender(
      <RunInspector {...baseProps} onSelectNode={onSelectNode} runState={failedRun} viewMode="graph" selectedNodeId={selected} />,
    );

    await waitFor(() => {
      const logsPanel = screen.getByTestId("logs-panel");
      expect(logsPanel).toBeVisible();
      expect(within(logsPanel).getByTestId("logs-tab-all")).toHaveAttribute("aria-selected", "true");
      expect(within(logsPanel).getByTestId("logs-tab-stderr")).toHaveAttribute("aria-selected", "false");
      expect(within(logsPanel).getByText("RuntimeError: boom")).toBeVisible();
    });
  });
});
