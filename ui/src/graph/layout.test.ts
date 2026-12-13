import { describe, expect, it } from "vitest";
import type { NodeSpec, OpEntry, RunState, Workflow, WorkflowLayout } from "../api/types.gen";
import { getPortIconColor } from "../components/FeatherIcon";
import {
  buildGraphElements,
  computeDagrePositions,
  estimateNodeDimensions,
  findClosestStage,
  findStageAtPosition,
  getOrderedStageIds,
  resolveNodePorts,
} from "./layout";
import { stageGroupId, type StageGroupGraphNode } from "./types";

const SAMPLE_OPS: Record<string, OpEntry> = {
  "standard_io/demo:AskFooOrWoo": {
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
  "standard_io/demo:Echo": {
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
    source: "builtin_packs/standard_io/src/standard_io/demo.py",
    valid: true,
    error: null,
  },
};

const SAMPLE_WORKFLOW: Workflow = {
  version: 1,
  name: "foo_or_woo",
  stages: {
    ask: { title: "1. Ask", require_approval: false },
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
      stage: "print",
      inputs: { text: { from_node: "pick", output: "choice" } },
    },
  },
};

describe("graph layout utilities (Task 6.8)", () => {
  it("preserves explicit stage order and appends implicit node stages", () => {
    expect(getOrderedStageIds(SAMPLE_WORKFLOW)).toEqual(["ask", "print"]);
  });

  it("computes left-to-right Dagre positions separating stages horizontally", () => {
    const positions = computeDagrePositions(SAMPLE_WORKFLOW, SAMPLE_OPS);
    expect(positions.pick).toBeDefined();
    expect(positions.echo).toBeDefined();
    expect(positions.echo.x).toBeGreaterThan(positions.pick.x);
  });

  it("builds stage group parent nodes before child workflow nodes and creates edges", () => {
    const runState: RunState = {
      id: "run-1",
      workflow_path: "examples/workflows/foo_or_woo.yaml",
      workflow_sha256: "abc",
      status: "RUNNING",
      decisions: [],
      recorded_ports: [],
      input_review_mode: "missing" as const,
      input_sources: {},
      run_inputs: {},
      owner_pid: 123,
      cancel_requested: false,
      pinned: false,
      created_at: 100,
      nodes: {
        pick: { node_id: "pick", status: "SUCCESS", cache_hit: true, attempt: 1, warnings: [] },
        echo: { node_id: "echo", status: "RUNNING", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [],
      stage_gates: {},
    };

    const { nodes, edges } = buildGraphElements(SAMPLE_WORKFLOW, {
      opsMap: SAMPLE_OPS,
      runState,
      readOnly: true,
    });

    const stageIndices = nodes
      .map((n, idx) => (n.type === "stageGroup" ? idx : -1))
      .filter((i) => i >= 0);
    const workflowIndices = nodes
      .map((n, idx) => (n.type === "workflowNode" ? idx : -1))
      .filter((i) => i >= 0);

    expect(stageIndices).toEqual([0, 1]);
    expect(Math.max(...stageIndices)).toBeLessThan(Math.min(...workflowIndices));

    const pickNode = nodes.find((n) => n.id === "pick");
    const echoNode = nodes.find((n) => n.id === "echo");
    expect(pickNode?.parentId).toBe(stageGroupId("ask"));
    expect(echoNode?.parentId).toBe(stageGroupId("print"));

    expect(edges).toHaveLength(1);
    expect(edges[0].source).toBe("pick");
    expect(edges[0].sourceHandle).toBe("out:choice");
    expect(edges[0].target).toBe("echo");
    expect(edges[0].targetHandle).toBe("in:text");
    expect(edges[0].animated).toBe(true);
  });

  it.each([
    { type: "str", media: "text/uri-list" },
    { type: "int", media: null },
  ] as const)("colors editor and run edges by source port $type ($media)", ({ type, media }) => {
    const producer = SAMPLE_OPS["standard_io/demo:AskFooOrWoo"];
    const opsMap = {
      ...SAMPLE_OPS,
      [producer.id]: { ...producer, outputs: [{ name: "choice", type, media }] },
    };
    const typeColor = getPortIconColor(type, media);
    const runState: RunState = {
      id: "run-1",
      workflow_path: "workflows/sample.yaml",
      workflow_sha256: "abc",
      status: "RUNNING",
      decisions: [],
      recorded_ports: [
        { node_id: "pick", port: "choice", direction: "output", status: "produced",
          value: { kind: "scalar", value: type === "str" ? "https://example.com" : 1 } },
      ],
      input_review_mode: "missing",
      input_sources: {},
      run_inputs: {},
      cancel_requested: false,
      pinned: false,
      created_at: 100,
      nodes: {
        pick: { node_id: "pick", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
        echo: { node_id: "echo", status: "PENDING", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [],
      stage_gates: {},
    };

    const [editorEdge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap }).edges;
    expect(editorEdge.data).toMatchObject({ portType: type, portMedia: media, typeColor });
    expect(editorEdge.style).toMatchObject({ stroke: typeColor, strokeWidth: 3, strokeOpacity: 0.75 });

    const [successfulEdge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap, runState }).edges;
    expect(successfulEdge.style).toMatchObject({ stroke: typeColor, strokeWidth: 3, strokeOpacity: 0.85 });

    runState.nodes.echo.status = "RUNNING";
    const [runningEdge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap, runState }).edges;
    expect(runningEdge.animated).toBe(true);
    expect(runningEdge.style).toMatchObject({ stroke: typeColor, strokeWidth: 3.5, strokeOpacity: 0.95 });

    runState.nodes.pick.status = "FAILED";
    const [failedEdge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap, runState }).edges;
    expect(failedEdge.animated).toBe(false);
    expect(failedEdge.style).toMatchObject({ stroke: "var(--color-status-failed)", strokeWidth: 3.5, strokeOpacity: 0.9 });

    runState.nodes.echo.status = "PENDING";
    runState.nodes.pick.status = "BLOCKED";
    const [blockedEdge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap, runState }).edges;
    expect(blockedEdge.style).toMatchObject({
      stroke: typeColor, strokeWidth: 2.5, strokeOpacity: 0.3, strokeDasharray: "6 4",
    });
  });

  it("uses the target port color when the source output port is unavailable", () => {
    const producer = SAMPLE_OPS["standard_io/demo:AskFooOrWoo"];
    const consumer = SAMPLE_OPS["standard_io/demo:Echo"];
    const opsMap = {
      [producer.id]: { ...producer, outputs: [] },
      [consumer.id]: { ...consumer, inputs: [{ ...consumer.inputs[0], media: "text/uri-list" }] },
    };

    const [edge] = buildGraphElements(SAMPLE_WORKFLOW, { opsMap }).edges;
    expect(edge.style?.stroke).toBe(getPortIconColor("str", "text/uri-list"));
  });

  it("honors saved sidecar layout positions when provided", () => {
    const savedLayout: WorkflowLayout = {
      schema: 1,
      nodes: {
        pick: { x: 100, y: 200 },
        echo: { x: 600, y: 250 },
      },
      viewport: { x: 0, y: 0, zoom: 1 },
    };

    const { absolutePositions } = buildGraphElements(SAMPLE_WORKFLOW, {
      layout: savedLayout,
      opsMap: SAMPLE_OPS,
    });

    expect(absolutePositions.pick).toEqual({ x: 100, y: 200 });
    expect(absolutePositions.echo).toEqual({ x: 600, y: 250 });
  });

  it("includes run snapshot nodes not present in workflow as new_in_run snapshot nodes", () => {
    const runStateWithExtraNode: RunState = {
      id: "run-extra",
      workflow_path: "examples/workflows/foo_or_woo.yaml",
      workflow_sha256: "abc",
      status: "SUCCESS",
      decisions: [],
      recorded_ports: [],
      input_review_mode: "missing" as const,
      input_sources: {},
      run_inputs: {},
      owner_pid: null,
      cancel_requested: false,
      pinned: false,
      created_at: 100,
      nodes: {
        pick: { node_id: "pick", status: "SUCCESS", cache_hit: true, attempt: 1, warnings: [] },
        echo: { node_id: "echo", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
        extra_op: { node_id: "extra_op", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [],
      stage_gates: {},
      workflow_snapshot: {
        version: 1,
        name: "foo_or_woo",
        stages: { ask: { title: "1. Ask" }, print: {} },
        nodes: {
          pick: { op: "standard_io/demo:AskFooOrWoo", stage: "ask" },
          echo: { op: "standard_io/demo:Echo", stage: "print" },
          extra_op: { op: "standard_io/demo:Echo", stage: "print" },
        },
      },
    };

    const { nodes } = buildGraphElements(SAMPLE_WORKFLOW, {
      opsMap: SAMPLE_OPS,
      runState: runStateWithExtraNode,
      readOnly: true,
    });

    const extraNode = nodes.find((n) => n.id === "extra_op");
    expect(extraNode).toBeDefined();
    expect(extraNode?.data.nodeId).toBe("extra_op");
    expect(extraNode?.data.readOnly).toBe(true);
  });

  it("includes nodes that only exist in runState.nodes when workflow_snapshot is missing", () => {
    const runStateOnlyNodes: RunState = {
      id: "run-no-snap",
      workflow_path: "foo.yaml",
      workflow_sha256: "abc",
      status: "SUCCESS",
      decisions: [],
      recorded_ports: [],
      input_review_mode: "missing" as const,
      input_sources: {},
      run_inputs: {},
      owner_pid: null,
      cancel_requested: false,
      pinned: false,
      created_at: 100,
      nodes: {
        pick: { node_id: "pick", status: "SUCCESS", cache_hit: true, attempt: 1, warnings: [] },
        fallback_node: { node_id: "fallback_node", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [],
      stage_gates: {},
    };

    const { nodes } = buildGraphElements(SAMPLE_WORKFLOW, {
      opsMap: SAMPLE_OPS,
      runState: runStateOnlyNodes,
    });
    const fallbackNode = nodes.find((n) => n.id === "fallback_node");
    expect(fallbackNode).toBeDefined();
    expect(fallbackNode?.data.nodeId).toBe("fallback_node");
  });

  it("positions snapshot-only nodes from runState.layout_snapshot when present", () => {
    const runStateWithLayout: RunState = {
      id: "run-snap-layout",
      workflow_path: "foo.yaml",
      workflow_sha256: "abc",
      status: "SUCCESS",
      decisions: [],
      recorded_ports: [],
      input_review_mode: "missing" as const,
      input_sources: {},
      run_inputs: {},
      owner_pid: null,
      cancel_requested: false,
      pinned: false,
      created_at: 100,
      nodes: {
        pick: { node_id: "pick", status: "SUCCESS", cache_hit: true, attempt: 1, warnings: [] },
        echo_2: { node_id: "echo_2", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [],
      stage_gates: {},
      workflow_snapshot: {
        version: 1,
        name: "wf",
        stages: { print: {} },
        nodes: {
          echo_2: { op: "standard_io/demo:Echo", stage: "print" },
        },
      },
      layout_snapshot: {
        schema: 1,
        nodes: {
          echo_2: { x: 408, y: 204 },
        },
        viewport: { x: 0, y: 0, zoom: 1 },
      },
    };

    const { absolutePositions } = buildGraphElements(SAMPLE_WORKFLOW, {
      opsMap: SAMPLE_OPS,
      runState: runStateWithLayout,
    });
    expect(absolutePositions["echo_2"]).toEqual({ x: 408, y: 204 });
  });

  it("dynamically sizes stage groups to fit custom/variable measured node widths and heights", () => {
    // Simulate nodes having non-standard, dynamic measured widths (e.g., 380px wide) and heights (220px tall)
    const { nodes } = buildGraphElements(SAMPLE_WORKFLOW, {
      opsMap: SAMPLE_OPS,
      measuredDimensions: {
        pick: { width: 380, height: 220 },
      },
    });

    const askGroup = nodes.find((n) => n.id === stageGroupId("ask"));
    expect(askGroup).toBeDefined();
    // Width should cleanly enclose the 380px wide node + 2 * STAGE_PAD_X (32px) = 444px
    expect(askGroup?.style?.width).toBe(380 + 32 * 2);
    // Height should cleanly enclose the 220px tall node + STAGE_PAD_TOP (48px) + STAGE_PAD_BOTTOM (52px) = 320px
    expect(askGroup?.style?.height).toBe(220 + 48 + 52);
  });

  it("marks non-empty stages as draggable with dragHandle when not readOnly", () => {
    const wfWithEmptyStage: Workflow = {
      ...SAMPLE_WORKFLOW,
      stages: {
        ...SAMPLE_WORKFLOW.stages,
        empty_stage: { title: "Empty Stage" },
      },
    };

    const editableElements = buildGraphElements(wfWithEmptyStage, {
      opsMap: SAMPLE_OPS,
      readOnly: false,
    });

    const askGroup = editableElements.nodes.find((n) => n.id === stageGroupId("ask"));
    const emptyGroup = editableElements.nodes.find((n) => n.id === stageGroupId("empty_stage"));

    expect(askGroup?.draggable).toBe(true);
    expect(askGroup?.dragHandle).toBe(".stage-drag-handle");
    expect(emptyGroup?.draggable).toBe(false);

    const readOnlyElements = buildGraphElements(wfWithEmptyStage, {
      opsMap: SAMPLE_OPS,
      readOnly: true,
    });

    const readOnlyAskGroup = readOnlyElements.nodes.find((n) => n.id === stageGroupId("ask"));
    expect(readOnlyAskGroup?.draggable).toBe(false);
  });

  it("elides stage group container for a single stage called main", () => {
    const singleMainWf: Workflow = {
      version: 1,
      name: "single_main_pipeline",
      stages: {
        main: { title: "Workflow" },
      },
      nodes: {
        ask: {
          op: "standard_io/demo:AskFooOrWoo",
          stage: "main",
          inputs: { prompt: "pick?" },
        },
        echo: {
          op: "standard_io/demo:Echo",
          stage: "main",
          inputs: { text: "hello" },
        },
      },
    };

    const savedLayout: WorkflowLayout = {
      schema: 1,
      nodes: {
        ask: { x: 50, y: 100 },
        echo: { x: 400, y: 150 },
      },
      viewport: { x: 0, y: 0, zoom: 1 },
    };

    const elements = buildGraphElements(singleMainWf, {
      layout: savedLayout,
      opsMap: SAMPLE_OPS,
    });

    // Zero stage group nodes rendered
    const stageGroups = elements.nodes.filter((n) => n.type === "stageGroup");
    expect(stageGroups).toHaveLength(0);

    // Only workflowNodes rendered
    const workflowNodes = elements.nodes.filter((n) => n.type === "workflowNode");
    expect(workflowNodes).toHaveLength(2);

    // Nodes have no parentId and their positions match absolute canvas coordinates
    const askNode = workflowNodes.find((n) => n.id === "ask");
    const echoNode = workflowNodes.find((n) => n.id === "echo");

    expect(askNode?.parentId).toBeUndefined();
    expect(askNode?.position).toEqual({ x: 50, y: 100 });

    expect(echoNode?.parentId).toBeUndefined();
    expect(echoNode?.position).toEqual({ x: 400, y: 150 });

    // stageGroupPositions for main defaults to { x: 0, y: 0 }
    expect(elements.stageGroupPositions.main).toEqual({ x: 0, y: 0 });
  });

  it("renders stage group container if a single stage has a non-main name", () => {
    const singleCustomStageWf: Workflow = {
      version: 1,
      name: "custom_stage_pipeline",
      stages: {
        etl: { title: "ETL Process" },
      },
      nodes: {
        echo: {
          op: "standard_io/demo:Echo",
          stage: "etl",
          inputs: { text: "data" },
        },
      },
    };

    const elements = buildGraphElements(singleCustomStageWf, {
      opsMap: SAMPLE_OPS,
    });

    // Stage group is rendered because stage name is not "main"
    const stageGroups = elements.nodes.filter((n) => n.type === "stageGroup");
    expect(stageGroups).toHaveLength(1);
    expect(stageGroups[0].id).toBe(stageGroupId("etl"));

    const echoNode = elements.nodes.find((n) => n.id === "echo");
    expect(echoNode?.parentId).toBe(stageGroupId("etl"));
  });

  describe("stage containment and proximity detection (Task 6.13)", () => {
    const mockStageNodes: Array<StageGroupGraphNode> = [
      {
        id: stageGroupId("stage_a"),
        type: "stageGroup",
        position: { x: 0, y: 0 },
        style: { width: 300, height: 400 },
        data: {
          stageId: "stage_a",
          title: "Stage A",
          requireApproval: false,
          nodeCount: 1,
        },
      },
      {
        id: stageGroupId("stage_b"),
        type: "stageGroup",
        position: { x: 400, y: 0 },
        style: { width: 300, height: 400 },
        data: {
          stageId: "stage_b",
          title: "Stage B",
          requireApproval: false,
          nodeCount: 1,
        },
      },
    ];

    it("finds stage ID when coordinates fall within stage bounding box", () => {
      // Inside stage_a
      expect(findStageAtPosition({ x: 150, y: 200 }, mockStageNodes)).toBe("stage_a");
      // Inside stage_b
      expect(findStageAtPosition({ x: 450, y: 50 }, mockStageNodes)).toBe("stage_b");
      // In the gap between stages
      expect(findStageAtPosition({ x: 350, y: 200 }, mockStageNodes)).toBeUndefined();
    });

    it("finds closest stage when coordinates are outside all stages", () => {
      // Closer to stage_a (center: 150, 200)
      expect(findClosestStage({ x: 310, y: 200 }, mockStageNodes)).toBe("stage_a");
      // Closer to stage_b (center: 550, 200)
      expect(findClosestStage({ x: 390, y: 200 }, mockStageNodes)).toBe("stage_b");
      // Empty stages array falls back to default stage ID
      expect(findClosestStage({ x: 100, y: 100 }, [], "fallback_stage")).toBe("fallback_stage");
    });

    it("resolves dynamic extra input ports when allow_extra_inputs is true (Task 3.3)", () => {
      const variadicOp: OpEntry = {
        id: "pack/mod:VariadicOp",
        pack: "pack",
        module: "mod",
        name: "VariadicOp",
        kind: "class",
        title: "Variadic",
        category: "Demo",
        cacheable: true,
        side_effects: "none",
        description: "",
        inputs: [{ name: "base", type: "str", nullable: false, required: true, default: null, media: null }],
        outputs: [{ name: "out", type: "str", media: null }],
        allow_extra_inputs: true,
        extra_inputs_type: {
          name: "extra",
          type: "file",
          media: "audio/wav",
          options: null,
          min: null,
          max: null,
          step: null,
          nullable: false,
          required: false,
          default: null,
        },
        source: "mod.py",
        valid: true,
        error: null,
      };

      const spec: NodeSpec = {
        op: "pack/mod:VariadicOp",
        stage: "s1",
        inputs: {
          base: "main",
          track_1: "audio1.wav",
          track_2: "audio2.wav",
        },
      };

      const wf: Workflow = {
        version: 1,
        name: "test",
        nodes: { node_1: spec },
      };

      const ports = resolveNodePorts("node_1", spec, wf, variadicOp);
      expect(ports.inputs).toHaveLength(3);
      expect(ports.inputs[0].name).toBe("base");
      expect(ports.inputs[1].name).toBe("track_1");
      expect(ports.inputs[1].type).toBe("file");
      expect(ports.inputs[1].media).toBe("audio/wav");
      expect(ports.inputs[2].name).toBe("track_2");
      expect(ports.inputs[2].type).toBe("file");
      expect(ports.inputs[2].media).toBe("audio/wav");
    });

    it("uses measuredDimensions in computeDagrePositions when provided", () => {
      const wf: Workflow = {
        version: 1,
        name: "test",
        stages: { s1: { title: "Stage 1" } },
        nodes: {
          node_a: { op: "pack/mod:OpA", stage: "s1", inputs: {} },
          node_b: { op: "pack/mod:OpB", stage: "s1", inputs: {} },
        },
      };

      // node_a is very tall (e.g. 400px with a multiline JSON input)
      const measured = {
        node_a: { width: 280, height: 400 },
        node_b: { width: 280, height: 80 },
      };

      const positions = computeDagrePositions(wf, {}, measured);
      expect(positions.node_a).toBeDefined();
      expect(positions.node_b).toBeDefined();
      // With dagre vertical spacing for parallel nodes in the same stage or sequential,
      // the vertical distance reflects node_a's height plus separation
      const yDiff = Math.abs(positions.node_b.y - positions.node_a.y);
      expect(yDiff).toBeGreaterThanOrEqual(200);
    });

    it("estimates larger heights for multiline and json ports in estimateNodeDimensions", () => {
      const basicDims = estimateNodeDimensions(1, 1, 1, [{ type: "str", value: "hello" }]);
      const jsonDims = estimateNodeDimensions(1, 1, 1, [{ type: "json", value: "{}" }]);
      const multilineDims = estimateNodeDimensions(1, 1, 1, [{ type: "str", value: "line1\nline2" }]);

      expect(jsonDims.height).toBeGreaterThan(basicDims.height);
      expect(multilineDims.height).toBeGreaterThan(basicDims.height);
    });
  });
});
