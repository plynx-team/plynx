import { renderWithTheme as render } from "../test/renderWithTheme";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { CheckpointState, DecisionOccurrence, OpEntry, RunState, Workflow } from "../api/types.gen";
import * as client from "../api/client";
import { createInitialRunState } from "../api/reducer";
import { OperationReset } from "./OperationReset";
import { RunInspector } from "./RunInspector";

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

    rerender(<RunInspector {...props} runState={run} viewMode="graph" selectedNodeId="second" />);
    expect(screen.getByTestId("node-inspector")).toContainElement(cards()[0]);
    expect(cards()).toHaveLength(2);
    expect(yes(0)[0]).toBeChecked();
    expect(yes(1)[0]).toBeChecked();
    fireEvent.click(within(cards()[1]).getAllByRole("radio", { name: "no" })[1]);
    fireEvent.click(submitBatch());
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
