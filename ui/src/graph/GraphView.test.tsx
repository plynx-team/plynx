import { useState } from "react";
import { renderWithTheme as render } from "../test/renderWithTheme";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { NodeRunState, OpEntry, RunState, WorkflowDocument } from "../api/types.gen";
import { RunInspector } from "../components/RunInspector";
import { RunDetail } from "../components/RunDetail";
import { RouterProvider } from "../router/Router";
import { GraphView } from "./GraphView";
import { OP_DRAG_MIME } from "./OpPalette";

vi.mock("../api/client", () => ({
  fetchOps: vi.fn(),
  fetchRunState: vi.fn(),
  fetchWorkflow: vi.fn(),
  subscribeRunEvents: vi.fn(),
  cancelRun: vi.fn(),
  resumeRun: vi.fn(),
  fetchNodeLogs: vi.fn(),
  fetchNodeCombinedLogs: vi.fn(),
  fetchNodeAgentTurns: vi.fn(),
}));

import * as client from "../api/client";

beforeAll(() => {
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
  vi.clearAllMocks();
});

const MOCK_OPS: Array<OpEntry> = [
  {
    id: "standard_io/demo:AskFooOrWoo",
    pack: "standard_io",
    module: "demo",
    name: "AskFooOrWoo",
    kind: "class",
    title: "Ask foo or woo",
    category: "Demo",
    cacheable: false,
    side_effects: "none",
    description: "Ask the user to pick foo or woo.",
    inputs: [
      {
        name: "prompt",
        type: "str",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: "foo or woo?",
      },
    ],
    outputs: [{ name: "choice", type: "str", media: null }],
    allow_extra_inputs: false,
    source: "builtin_packs/standard_io/src/standard_io/demo.py",
    valid: true,
    error: null,
  },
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
    description: "Echo text",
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
    source: "builtin_packs/standard_io/src/standard_io/demo.py",
    valid: true,
    error: null,
  },
];

const MOCK_WORKFLOW_DOC: WorkflowDocument = {
  workflow: {
    version: 1,
    name: "foo_or_woo",
    stages: {
      ask: { title: "1. Ask", require_approval: false },
      print: { title: "2. Print", require_approval: true },
    },
    nodes: {
      pick: {
        op: "standard_io/demo:AskFooOrWoo",
        title: "Pick one",
        stage: "ask",
        inputs: { prompt: "foo or woo?" },
      },
      echo: {
        op: "standard_io/demo:Echo",
        title: "Echo result",
        stage: "print",
        inputs: { text: { from_node: "pick", output: "choice" } },
      },
    },
  },
  layout: null,
};

const MOCK_RUN_STATE: RunState = {
  id: "20261118_001500_abcdef",
  workflow_path: "examples/workflows/foo_or_woo.yaml",
  workflow_sha256: "abc123",
  status: "RUNNING",
  decisions: [],
  recorded_ports: [],
  input_review_mode: "missing" as const,
  input_sources: {},
  run_inputs: {},
  owner_pid: 999,
  cancel_requested: false,
  pinned: false,
  created_at: 1731800000,
  started_at: 1731800001,
  finished_at: null,
  error: null,
  nodes: {
    pick: {
      node_id: "pick",
      status: "SUCCESS",
      cache_hit: true,
      attempt: 1,
    warnings: [],
    },
    echo: {
      node_id: "echo",
      status: "RUNNING",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
  },
  checkpoints: [],
  stage_gates: {},
};

describe("GraphView component (Task 6.8)", () => {
  it.each([["day", "light"], ["night", "dark"]])("renders the cross grid in %s mode", (theme, mode) => {
    localStorage.setItem("plynx:ui:theme", theme);
    try {
      const { container } = render(<GraphView workflowDoc={MOCK_WORKFLOW_DOC} ops={MOCK_OPS} />);
      expect(container.querySelector(".react-flow")).toHaveClass(mode);
      const background = screen.getByTestId("rf__background");
      expect(background.style.getPropertyValue("--xy-background-pattern-color-props")).toBe("var(--canvas-grid)");
      expect(background.querySelector("pattern path.cross")).toHaveAttribute("stroke-width", "1");
      const minimap = screen.getByTestId("rf__minimap");
      expect(minimap.style.getPropertyValue("--xy-minimap-mask-background-color-props")).toContain("var(--bg-app)");
    } finally {
      localStorage.removeItem("plynx:ui:theme");
    }
  });

  it("renders stage group nodes, workflow nodes, live statuses, and cache hit badges", () => {
    const onSelect = vi.fn();
    render(
      <GraphView
        workflowDoc={MOCK_WORKFLOW_DOC}
        runState={MOCK_RUN_STATE}
        ops={MOCK_OPS}
        onSelectNode={onSelect}
        readOnly={true}
      />,
    );

    expect(screen.getByTestId("graph-view")).toBeInTheDocument();
    expect(screen.getByTestId("stage-group-ask")).toBeInTheDocument();
    expect(screen.getByTestId("stage-group-print")).toBeInTheDocument();
    expect(screen.getByText("1. Ask")).toBeInTheDocument();
    expect(screen.getByText("2. Print")).toBeInTheDocument();

    expect(screen.getByTestId("graph-node-pick")).toBeInTheDocument();
    expect(screen.getByTestId("graph-node-status-pick")).toHaveTextContent("SUCCESS");
    expect(screen.getByTestId("graph-node-cache-pick")).toHaveTextContent("cache hit");

    expect(screen.getByTestId("graph-node-echo")).toBeInTheDocument();
    expect(screen.getByTestId("graph-node-status-echo")).toHaveTextContent("RUNNING");
    expect(screen.getByTestId("graph-node-echo")).toHaveClass(
      "flow-node",
      "node-running-status-running",
    );
    expect(screen.getByText("foo_or_woo")).toBeInTheDocument();
  });

  it.each(["Editor", "RunInspector"] as const)("highlights connected edges on node selection in %s", async mode => {
    const measurements: Array<() => void> = [];
    class NodeResizeObserver {
      constructor(private readonly callback: ResizeObserverCallback) {}
      observe(target: Element) {
        if (!target.classList.contains("react-flow__node")) return;
        Object.defineProperties(target, {
          offsetWidth: { value: 260 },
          offsetHeight: { value: 104 },
        });
        measurements.push(() => this.callback([{ target } as ResizeObserverEntry], this));
      }
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", NodeResizeObserver);
    vi.mocked(client.fetchNodeLogs).mockResolvedValue({ lines: [], offset: 0 });
    vi.mocked(client.fetchNodeCombinedLogs).mockResolvedValue({
      entries: [],
      next_seq: 0,
      ordered: true,
    });
    vi.mocked(client.fetchNodeAgentTurns).mockResolvedValue({ schema: 1, turns: [] });
    vi.mocked(client.subscribeRunEvents).mockReturnValue(() => {});
    const op = "standard_io/demo:Echo";
    const opsMap = Object.fromEntries(MOCK_OPS.map(entry => [entry.id, entry]));
    const workflowDoc: WorkflowDocument = {
      workflow: {
        version: 1,
        nodes: {
          a: { op, inputs: { text: "A" } },
          b: { op, inputs: { text: "$a.text" } },
          c: { op, inputs: { text: "$b.text" } },
          d: { op, inputs: { text: "$a.text" } },
        },
      },
    };
    const runState: RunState = {
      ...MOCK_RUN_STATE,
      workflow_snapshot: workflowDoc.workflow,
      nodes: {},
    };
    function GraphUnderTest() {
      const [selectedNodeId, onSelectNode] = useState<string>();
      const [selectedEdgeId, onSelectEdge] = useState<string>();
      return mode === "Editor" ? (
        <GraphView workflowDoc={workflowDoc} ops={MOCK_OPS} readOnly={false}
          selectedNodeId={selectedNodeId} onSelectNode={onSelectNode}
          selectedEdgeId={selectedEdgeId} onSelectEdge={onSelectEdge} />
      ) : (
        <RunInspector runState={runState} viewMode="graph" ops={MOCK_OPS} opsMap={opsMap}
          selectedNodeId={selectedNodeId} onSelectNode={onSelectNode} onPreviewArtifact={vi.fn()} />
      );
    }

    try {
      render(<GraphUnderTest />);
      const flushMeasurements = () => act(() => measurements.splice(0).forEach(measure => measure()));
      const getEdge = (id: string) => screen.getByTestId(`rf__edge-${id}`);
      const incomingId = "a.text->b.text";
      const outgoingId = "b.text->c.text";
      const unrelatedId = "a.text->d.text";
      await waitFor(() => {
        flushMeasurements();
        expect(getEdge(incomingId)).toBeInTheDocument();
      });
      const path = (edge: HTMLElement) => edge.querySelector<SVGPathElement>(".react-flow__edge-path")!.style;

      fireEvent.click(screen.getByTestId("graph-node-b"));
      await waitFor(() => {
        flushMeasurements();
        expect(getEdge(incomingId)).toHaveClass("is-connected-edge");
      });
      const incoming = getEdge(incomingId);
      const outgoing = getEdge(outgoingId);
      const unrelated = getEdge(unrelatedId);
      for (const edge of [incoming, outgoing]) {
        expect(edge).toHaveClass("is-connected-edge");
        expect(path(edge).stroke).toBe("var(--port-str)");
        expect(path(edge).strokeOpacity).toBe("1");
        expect(path(edge).strokeWidth).toBe("4.5");
      }
      expect(unrelated).toHaveClass("is-dimmed-edge");
      expect(path(unrelated).strokeOpacity).toBe("0.18");
      expect(path(unrelated).strokeWidth).toBe("2");

      if (mode === "Editor") {
        fireEvent.click(unrelated);
        await waitFor(() => {
          flushMeasurements();
          expect(getEdge(unrelatedId)).toHaveClass("is-selected-edge");
        });
        const selected = getEdge(unrelatedId);
        expect(path(selected).stroke).toBe("var(--color-primary)");
        expect(path(selected).strokeOpacity).toBe("1");
        expect(path(selected).strokeWidth).toBe("5");
        expect(getEdge(incomingId)).toHaveClass("is-dimmed-edge");
        expect(path(getEdge(incomingId)).strokeOpacity).toBe("0.22");
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("supports expandable Markdown description, inline socket editing, and inline output preview icon on nodes", () => {
    const onLiteralChange = vi.fn();
    const onPreviewOutput = vi.fn();

    render(
      <GraphView
        workflowDoc={MOCK_WORKFLOW_DOC}
        runState={MOCK_RUN_STATE}
        ops={MOCK_OPS}
        onLiteralChange={onLiteralChange}
        onPreviewOutput={onPreviewOutput}
        readOnly={false}
      />,
    );

    // 1. Expand Markdown description on 'pick' node
    expect(screen.queryByTestId("node-description-pick")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("node-desc-toggle-pick"));
    expect(screen.getByTestId("node-description-pick")).toHaveTextContent(
      "Ask the user to pick foo or woo.",
    );

    // 2. Edit unwired input socket inline on 'pick' node + expand to multiline textarea
    const inputField = screen.getByTestId("node-input-pick-prompt");
    expect(inputField).toHaveValue("foo or woo?");
    fireEvent.change(inputField, { target: { value: "updated prompt" } });
    expect(onLiteralChange).toHaveBeenCalledWith("pick", "prompt", "updated prompt");

    fireEvent.click(screen.getByTestId("node-input-expand-pick-prompt"));
    expect(screen.getByTestId("node-input-pick-prompt").tagName).toBe("TEXTAREA");

    // 3. Click compact inline eye icon on completed 'pick.choice' output port
    fireEvent.click(screen.getByTestId("node-output-preview-pick-choice"));
    expect(onPreviewOutput).toHaveBeenCalledWith("pick", {
      name: "choice",
      type: "str",
      media: null,
    });
  });

  it("toggles between Stepper and Graph views in RunDetail and displays live status updates", async () => {
    let emitEvent: ((ev: Parameters<Parameters<typeof client.subscribeRunEvents>[1]>[0]) => void) | undefined;

    vi.mocked(client.fetchOps).mockResolvedValue(MOCK_OPS);
    vi.mocked(client.fetchRunState).mockResolvedValue(MOCK_RUN_STATE);
    vi.mocked(client.fetchWorkflow).mockResolvedValue(MOCK_WORKFLOW_DOC);
    vi.mocked(client.subscribeRunEvents).mockImplementation((_runId, cb) => {
      emitEvent = cb;
      return () => {};
    });

    render(
      <RouterProvider>
        <RunDetail runId={MOCK_RUN_STATE.id} />
      </RouterProvider>,
    );

    // Stepper is default
    await waitFor(() => {
      expect(screen.getByText("Workflow Stages (Stepper)")).toBeInTheDocument();
    });
    expect(screen.getByTestId("view-toggle-stepper")).toHaveAttribute(
      "aria-selected",
      "true",
    );

    // Toggle to Graph view
    fireEvent.click(screen.getByTestId("view-toggle-graph"));

    await waitFor(() => {
      expect(screen.getByText("Workflow DAG (Graph)")).toBeInTheDocument();
      expect(screen.getByTestId("graph-view")).toBeInTheDocument();
    });

    expect(screen.getByTestId("graph-node-status-echo")).toHaveTextContent("RUNNING");

    vi.mocked(client.fetchRunState).mockResolvedValue({
      ...MOCK_RUN_STATE,
      nodes: {...MOCK_RUN_STATE.nodes, echo: {...MOCK_RUN_STATE.nodes.echo, status: "SUCCESS"}},
    });
    // Emit live SSE node_status update -> echo transitions to SUCCESS
    emitEvent?.({
      seq: 2,
      ts: 1731800005,
      type: "node_status",
      data: {
        run_id: MOCK_RUN_STATE.id,
        node_id: "echo",
        status: "SUCCESS",
        cache_hit: false,
        attempt: 1,
      warnings: [],
      },
    });

    await waitFor(() => {
      expect(screen.getByTestId("graph-node-status-echo")).toHaveTextContent("SUCCESS");
    });

    // Toggle back to Stepper
    fireEvent.click(screen.getByTestId("view-toggle-stepper"));
    await waitFor(() => {
      expect(screen.getByText("Workflow Stages (Stepper)")).toBeInTheDocument();
    });
  });

  it("renders not_in_run nodes visually crossed out and new_in_run nodes highlighted", () => {
    const diffRunState: RunState = {
      ...MOCK_RUN_STATE,
      nodes: {
        pick: {
          node_id: "pick",
          status: "SUCCESS",
          cache_hit: true,
          attempt: 1,
        warnings: [],
        },
      },
      workflow_snapshot: {
        version: 1,
        name: "foo_or_woo",
        stages: { ask: { title: "1. Ask" } },
        nodes: {
          pick: {
            op: "standard_io/demo:AskFooOrWoo",
            title: "Pick one",
            stage: "ask",
          },
        },
      },
    };

    const diff = {
      hasChanges: true,
      nodes: {
        pick: {
          nodeId: "pick",
          status: "unchanged" as const,
          opChanged: false,
          changedInputs: {},
        },
        echo: {
          nodeId: "echo",
          status: "not_in_run" as const,
          opChanged: false,
          changedInputs: {},
        },
      },
      removedNodeIds: [],
    };

    render(
      <GraphView
        workflowDoc={MOCK_WORKFLOW_DOC}
        runState={diffRunState}
        runDiff={diff}
        ops={MOCK_OPS}
        readOnly={true}
      />,
    );

    const echoNode = screen.getByTestId("graph-node-echo");
    expect(echoNode).toHaveClass("is-not-in-run");
    expect(echoNode).toHaveAttribute("data-node-status", "NOT_IN_RUN");
    expect(screen.getByTestId("graph-node-diff-echo")).toHaveTextContent("NOT IN RUN");
  });

  it("renders stage drag area and handle for non-empty stages", () => {
    render(
      <GraphView
        workflowDoc={MOCK_WORKFLOW_DOC}
        ops={MOCK_OPS}
        readOnly={false}
      />,
    );

    const askDragArea = screen.getByTestId("stage-drag-area-ask");
    expect(askDragArea).toHaveClass("stage-drag-handle");

    const askBadge = screen.getByTestId("stage-badge-ask");
    expect(askBadge).toHaveClass("stage-drag-handle");
  });

  it("detects stage under cursor during dragover and calls onDropOp with detected stage", () => {
    const onDropOp = vi.fn();
    render(
      <GraphView
        workflowDoc={MOCK_WORKFLOW_DOC}
        ops={MOCK_OPS}
        readOnly={false}
        onDropOp={onDropOp}
      />,
    );

    const graphView = screen.getByTestId("graph-view");
    const askStage = screen.getByTestId("stage-group-ask");
    expect(askStage).not.toHaveClass("is-drop-target");

    // Drag over within the bounding box of stage "ask" (position.x = 8, width = 324, position.y = 12)
    fireEvent.dragOver(graphView, {
      clientX: 50,
      clientY: 50,
      dataTransfer: {
        types: [OP_DRAG_MIME],
      },
    });

    // Wait for the re-render with is-drop-target
    expect(screen.getByTestId("stage-group-ask")).toHaveClass("is-drop-target");

    // Drop op into stage "ask"
    fireEvent.drop(graphView, {
      clientX: 50,
      clientY: 50,
      dataTransfer: {
        getData: (type: string) =>
          type === OP_DRAG_MIME ? "standard_io/text:Concat" : "",
      },
    });

    expect(onDropOp).toHaveBeenCalledWith(
      "standard_io/text:Concat",
      expect.any(Object),
      "ask",
    );
  });

  it("hides WorkflowNode output preview eye button for binary and oversized outputs while showing it for directories", () => {
    const opsWithMixedOutputs = [
      ...MOCK_OPS,
      {
        id: "demo/export:MixedOut",
        pack: "demo",
        module: "export",
        name: "MixedOut",
        kind: "class" as const,
        title: "Mixed Outputs",
        category: "Demo",
        cacheable: true,
        side_effects: "none" as const,
        description: "",
        inputs: [],
        outputs: [
          { name: "ok_text", type: "file" as const, media: "text/plain" },
          { name: "deck", type: "file" as const, media: null },
          { name: "dir_out", type: "directory" as const, media: null },
          { name: "big_log", type: "file" as const, media: "text/plain" },
        ],
        allow_extra_inputs: false,
        source: "export.py",
        valid: true,
        error: null,
      },
    ];
    const wfDoc = {
      workflow: {
        version: 1 as const,
        name: "mixed_eye_test",
        nodes: {
          exporter: { op: "demo/export:MixedOut", stage: "main", inputs: {} },
        },
      },
    };
    const runState = {
      ...MOCK_RUN_STATE,
      status: "SUCCESS" as const,
      workflow_snapshot: wfDoc.workflow,
      nodes: {
        exporter: {
          node_id: "exporter",
          status: "SUCCESS" as const,
          cache_hit: false,
          attempt: 1,
          warnings: [],
        },
      },
      recorded_ports: [
        {
          node_id: "exporter",
          port: "ok_text",
          direction: "output" as const,
          status: "produced" as const,
          value: { kind: "file", sha256: "1".repeat(64), filename: "notes.txt", media: "text/plain", size_bytes: 64 },
        },
        {
          node_id: "exporter",
          port: "deck",
          direction: "output" as const,
          status: "produced" as const,
          value: { kind: "file", sha256: "2".repeat(64), filename: "slides.pptx", size_bytes: 4096 },
        },
        {
          node_id: "exporter",
          port: "dir_out",
          direction: "output" as const,
          status: "produced" as const,
          value: { kind: "directory", tree_sha256: "3".repeat(64), entries: [] },
        },
        {
          node_id: "exporter",
          port: "big_log",
          direction: "output" as const,
          status: "produced" as const,
          value: {
            kind: "file",
            sha256: "4".repeat(64),
            filename: "huge.log",
            media: "text/plain",
            size_bytes: 2 * 1024 * 1024 + 1,
          },
        },
      ],
    };

    render(
      <GraphView
        workflowDoc={wfDoc}
        runState={runState}
        ops={opsWithMixedOutputs}
        onPreviewOutput={vi.fn()}
        readOnly={true}
      />,
    );

    expect(screen.getByTestId("node-output-preview-exporter-ok_text")).toBeInTheDocument();
    expect(screen.queryByTestId("node-output-preview-exporter-deck")).toBeNull();
    expect(screen.getByTestId("node-output-preview-exporter-dir_out")).toBeInTheDocument();
    expect(screen.queryByTestId("node-output-preview-exporter-big_log")).toBeNull();
  });
});

describe("graph input widgets", () => {
  const prompt = MOCK_OPS[0].inputs[0];
  const op: OpEntry = {
    ...MOCK_OPS[0],
    inputs: [
      prompt,
      { ...prompt, name: "suffix", default: "" },
      { ...prompt, name: "count", type: "int", default: 0 },
      { ...prompt, name: "fixed" },
      { ...prompt, name: "required", required: true, default: null },
    ],
  };
  const doc: WorkflowDocument = { workflow: {
    version: 1,
    stages: { main: { inputs: [{ ref: "$pick.prompt", label: "Question" }] } },
    nodes: { pick: { op: op.id, inputs: { fixed: "" } } },
  } };

  it("collapses only untouched defaults and protects pinned inputs without hiding any sockets", () => {
    render(<GraphView workflowDoc={doc} ops={[op]} readOnly={false} />);
    const toggle = screen.getByTestId("node-toggle-defaults-pick");
    expect(toggle).toHaveTextContent("+ 2 defaults");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    for (const port of op.inputs) expect(screen.getByTestId(`handle-in-pick-${port.name}`)).toBeInTheDocument();
    expect(screen.getByTitle("Stage input: prompt")).toHaveTextContent("Question");
    expect(screen.queryByTestId("node-input-pick-prompt")).not.toBeInTheDocument();
    expect(screen.getByTestId("node-input-pick-required")).toBeEnabled();
    expect(screen.getByTestId("node-input-pick-fixed")).toBeEnabled();
    expect(screen.queryByTestId("node-input-pick-suffix")).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByTestId("node-input-pick-suffix")).toBeEnabled();
    expect(screen.getByTestId("node-input-pick-count")).toBeEnabled();
    expect(toggle).toHaveTextContent("Hide defaults");
    fireEvent.click(toggle);
    expect(screen.queryByTestId("node-input-pick-count")).not.toBeInTheDocument();
  });

  it("keeps submitted overrides and exposed values visible in runs while collapsing recorded defaults", () => {
    const run: RunState = {
      ...MOCK_RUN_STATE, workflow_snapshot: doc.workflow,
      run_inputs: { "pick.suffix": "Override" }, input_sources: { "pick.suffix": "stage" },
      recorded_ports: [
        { node_id: "pick", port: "count", direction: "input", status: "consumed", value: { kind: "scalar", value: 0 } },
        { node_id: "pick", port: "suffix", direction: "input", status: "submitted", value: "Override" },
        { node_id: "pick", port: "prompt", direction: "input", status: "consumed", value: { kind: "scalar", value: "Ask" } },
      ],
    };
    render(<GraphView workflowDoc={doc} runState={run} ops={[op]} readOnly />);
    expect(screen.getByText("submitted · Override")).toBeInTheDocument();
    expect(screen.getByText("consumed · Ask")).toBeInTheDocument();
    expect(screen.queryByText("consumed · 0")).not.toBeInTheDocument();
    const toggle = screen.getByTestId("node-toggle-defaults-pick");
    expect(toggle).toHaveTextContent("+ 1 default");
    fireEvent.click(toggle);
    expect(screen.getByText("consumed · 0")).toBeInTheDocument();
  });
});

describe("operation progress on Graph cards", () => {
  const now = () => Date.now() / 1000;
  const view = (patch: Partial<NodeRunState>) => (
    <GraphView
      workflowDoc={MOCK_WORKFLOW_DOC}
      runState={{ ...MOCK_RUN_STATE, nodes: { echo: { ...MOCK_RUN_STATE.nodes!.echo, ...patch } } }}
      ops={MOCK_OPS}
      readOnly={true}
    />
  );
  // React Flow hides unmeasured cards in jsdom, so role queries need `hidden`.
  const bar = (total: number | null) => ({
    desc: "Fitting", n: 7, total, unit: "round", postfix: "", started_at: now() - 75, updated_at: now(),
  });

  it("shows the label, count and percentage with a bar in the header", () => {
    render(view({ progress: bar(28) }));
    const card = screen.getByTestId("graph-node-echo");
    const element = screen.getByRole("progressbar", { hidden: true });
    expect(element.closest(".flow-node-header")).not.toBeNull();
    expect(element).toHaveAttribute("aria-label", "Fitting");
    expect(element).toHaveAttribute("aria-valuenow", "7");
    expect(element.firstElementChild).toHaveStyle({ width: "25%" });
    expect(card).toHaveTextContent("7/28");
    expect(card).toHaveTextContent("25%");
    expect(card).not.toHaveTextContent("elapsed");
  });

  it("shows elapsed time and no percentage for an unknown total", () => {
    render(view({ progress: bar(null) }));
    const card = screen.getByTestId("graph-node-echo");
    const element = screen.getByRole("progressbar", { hidden: true });
    expect(element).toHaveAttribute("aria-label", "Fitting");
    expect(element).not.toHaveAttribute("aria-valuenow");
    expect(card).toHaveTextContent("7 round");
    expect(card).toHaveTextContent("1m elapsed");
    expect(card).not.toHaveTextContent("%");
    expect(card.querySelector(".op-progress-track")).toBeNull();
  });

  it("marks where a failed operation stopped", () => {
    render(view({ status: "FAILED", progress: bar(28) }));
    expect(screen.getByTestId("graph-node-echo")).toHaveTextContent("Stopped at 7/28");
    expect(screen.getByRole("progressbar", { hidden: true }).closest(".op-progress")).toHaveClass("failed");
  });

  it("looks the same as before without progress", () => {
    render(view({}));
    expect(screen.queryByRole("progressbar", { hidden: true })).toBeNull();
    expect(screen.getByTestId("graph-node-echo").querySelector(".op-progress")).toBeNull();
  });
});
