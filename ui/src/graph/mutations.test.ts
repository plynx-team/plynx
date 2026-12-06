import { describe, expect, it } from "vitest";
import type { OpEntry, Workflow, WorkflowLayout } from "../api/types.gen";
import {
  addNodeToWorkflow,
  addStageToWorkflow,
  connectEdgeInWorkflow,
  deleteNodeFromWorkflow,
  deleteStageFromWorkflow,
  duplicateNodeInWorkflow,
  generateNodeId,
  generateStageId,
  prepareWorkflowForSave,
  reorderStagesInWorkflow,
  toggleStagePortInWorkflow,
  updateNodeInWorkflow,
  updateStageFieldLabelInWorkflow,
  toSnakeCaseId,
  updateStageInWorkflow,
} from "./mutations";

const CONCAT_OP: OpEntry = {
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
  source: "builtin_packs/standard_io/src/standard_io/text.py",
  valid: true,
  error: null,
};

const BASE_WORKFLOW: Workflow = {
  version: 1,
  name: "demo",
  stages: {
    ask: { title: "1. Ask", require_approval: false },
    print: { title: "2. Print", require_approval: false },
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
      title: "Echo",
      stage: "print",
      inputs: { text: { from_node: "pick", output: "choice" } },
    },
  },
};

const BASE_LAYOUT: WorkflowLayout = {
  schema: 1,
  nodes: {
    pick: { x: 40, y: 60 },
    echo: { x: 420, y: 60 },
  },
  viewport: { x: 0, y: 0, zoom: 1 },
};

describe("graph mutations (Task 6.9)", () => {
  it("converts names to valid snake_case node IDs and deduplicates", () => {
    expect(toSnakeCaseId("AskFooOrWoo")).toBe("ask_foo_or_woo");
    expect(toSnakeCaseId("123Test")).toBe("n_123_test");
    expect(generateNodeId("Concat", ["pick", "echo"])).toBe("concat");
    expect(generateNodeId("Concat", ["concat", "concat_2"])).toBe("concat_3");
  });

  it("adds a new node to the chosen stage with layout coordinates", () => {
    const res = addNodeToWorkflow(BASE_WORKFLOW, BASE_LAYOUT, CONCAT_OP, {
      stageId: "print",
    });

    expect(res.nodeId).toBe("concat");
    expect(res.workflow.nodes?.concat).toEqual({
      op: CONCAT_OP.id,
      title: CONCAT_OP.title,
      stage: "print",
      inputs: {},
    });
    expect(res.layout.nodes.concat).toBeDefined();
  });

  it("duplicates a node with cloned inputs and offset layout position", () => {
    const res = duplicateNodeInWorkflow(BASE_WORKFLOW, BASE_LAYOUT, "echo");
    expect(res).not.toBeNull();
    expect(res!.nodeId).toBe("echo_copy");
    expect(res!.workflow.nodes?.echo_copy?.op).toBe("standard_io/demo:Echo");
    expect(res!.workflow.nodes?.echo_copy?.inputs).toEqual({
      text: { from_node: "pick", output: "choice" },
    });
    expect(res!.layout.nodes.echo_copy.x).toBeGreaterThan(BASE_LAYOUT.nodes.echo.x);
  });

  it("deletes a node and removes dangling input references in downstream nodes", () => {
    const res = deleteNodeFromWorkflow(BASE_WORKFLOW, BASE_LAYOUT, "pick");
    expect(res.workflow.nodes?.pick).toBeUndefined();
    expect(res.layout.nodes.pick).toBeUndefined();
    // Downstream reference to $pick.choice is cleaned up
    expect(res.workflow.nodes?.echo?.inputs).toEqual({});
  });

  it("creates, updates, and deduplicates stage IDs", () => {
    expect(generateStageId("Data Prep", ["ask", "print"])).toBe("data_prep");
    expect(generateStageId("ask", ["ask", "print"])).toBe("ask_2");

    const addRes = addStageToWorkflow(BASE_WORKFLOW, "eval", "Evaluation", {
      requireApproval: true,
    });
    expect(addRes.stageId).toBe("eval");
    expect(addRes.workflow.stages?.eval).toEqual({
      title: "Evaluation",
      require_approval: true,
    });

    const updateRes = updateStageInWorkflow(addRes.workflow, "eval", {
      title: "Final Evaluation",
      require_approval: false,
    });
    expect(updateRes.stages?.eval).toEqual({
      title: "Final Evaluation",
      require_approval: false,
    });
  });

  it("deletes a stage and reassigns member nodes to default main stage", () => {
    const res = deleteStageFromWorkflow(BASE_WORKFLOW, BASE_LAYOUT, "print", {
      reassignToStageId: "main",
    });
    expect(res.workflow.stages?.print).toBeUndefined();
    // echo was moved to main
    expect(res.workflow.nodes?.echo?.stage).toBe("main");
    // pick was in ask and remains in ask
    expect(res.workflow.nodes?.pick?.stage).toBe("ask");
  });

  it("deletes a stage and deletes all member nodes when deleteNodes is true", () => {
    const res = deleteStageFromWorkflow(BASE_WORKFLOW, BASE_LAYOUT, "print", {
      deleteNodes: true,
    });
    expect(res.workflow.stages?.print).toBeUndefined();
    expect(res.workflow.nodes?.echo).toBeUndefined();
    expect(res.layout.nodes.echo).toBeUndefined();
  });

  it("reorders stages and prevents invalid DAG backwards edge order", () => {
    // pick in ask -> echo in print. Valid order: ask, print
    const invalid = reorderStagesInWorkflow(BASE_WORKFLOW, ["print", "ask"]);
    expect(invalid.success).toBe(false);
    if (!invalid.success) {
      expect(invalid.reason).toContain("depends on");
    }

    // Adding an independent stage 'prep' before 'ask'
    const wfWithPrep = addStageToWorkflow(BASE_WORKFLOW, "prep", "Prep").workflow;
    const valid = reorderStagesInWorkflow(wfWithPrep, ["prep", "ask", "print"]);
    expect(valid.success).toBe(true);
    if (valid.success) {
      expect(Object.keys(valid.workflow.stages ?? {})).toEqual(["prep", "ask", "print"]);
    }
  });
});

describe("stage port declarations", () => {
  const exposed = { ref: "$pick.prompt", label: "Question" };
  const featured = { ref: "$pick.choice", label: "Answer" };
  const withInput = toggleStagePortInWorkflow(BASE_WORKFLOW, "pick", "prompt", "input", "Question");
  const pinned = toggleStagePortInWorkflow(withInput, "pick", "choice", "output", "Answer");

  it("unfixes pinned inputs, preserves labels on save, and toggles both directions independently", () => {
    expect(BASE_WORKFLOW.nodes?.pick.inputs?.prompt).toBe("foo or woo?");
    expect(pinned.nodes?.pick.inputs).toEqual({});
    expect(prepareWorkflowForSave(pinned).stages?.ask).toMatchObject({ inputs: [exposed], outputs: [featured] });
    const noInput = toggleStagePortInWorkflow(pinned, "pick", "prompt", "input");
    expect(noInput.stages?.ask).toMatchObject({ inputs: [], outputs: [featured] });
    expect(noInput.nodes?.pick.inputs).toEqual({});
    expect(toggleStagePortInWorkflow(noInput, "pick", "choice", "output").stages?.ask.outputs).toEqual([]);
    expect(toggleStagePortInWorkflow(pinned, "missing", "x", "input")).toBe(pinned);
    expect(toggleStagePortInWorkflow(pinned, "echo", "text", "input")).toBe(pinned);
  });

  it("materializes implicit main, trims labels, and falls back to the port name for a blank label", () => {
    const wf = toggleStagePortInWorkflow({ version: 1, nodes: { n: { op: "op" } } }, "n", "x", "input");
    expect(wf.stages?.main.inputs).toEqual([{ ref: "$n.x", label: "x" }]);
    const renamed = updateStageFieldLabelInWorkflow(wf, "main", "input", "$n.x", "  My label ");
    expect(renamed.stages?.main.inputs?.[0].label).toBe("My label");
    expect(updateStageFieldLabelInWorkflow(renamed, "main", "input", "$n.x", " ").stages?.main.inputs?.[0].label).toBeNull();
  });

  it("removes only the exposed input when wiring or fixing that port", () => {
    const wired = connectEdgeInWorkflow(pinned, "echo", "text", "pick", "prompt");
    const literal = updateNodeInWorkflow(pinned, "pick", { ...pinned.nodes!.pick, inputs: { prompt: false } });
    for (const wf of [wired, literal]) {
      expect(wf.stages?.ask).toMatchObject({ inputs: [], outputs: [featured] });
    }
    expect(wired.nodes?.pick.inputs?.prompt).toEqual({ from_node: "echo", output: "text" });
    expect(literal.nodes?.pick.inputs?.prompt).toBe(false);
  });

  it("removes deleted node references across stages and preserves similarly named nodes", () => {
    const other = { ref: "$pick_copy.choice" };
    const wf = { ...pinned, stages: { ...pinned.stages, print: { inputs: [exposed], outputs: [other, featured] } } };
    const deleted = deleteNodeFromWorkflow(wf, BASE_LAYOUT, "pick").workflow;
    expect(deleted.stages?.ask).toMatchObject({ inputs: [], outputs: [] });
    expect(deleted.stages?.print).toEqual({ inputs: [], outputs: [other] });
  });

  it("carries stage fields in declaration order on node and stage moves, retaining existing destination labels", () => {
    const first = { ref: "$echo.text" };
    const duplicate = { ...exposed, label: "Existing" };
    const wf = { ...pinned, stages: { ...pinned.stages, print: { inputs: [duplicate], outputs: [first] } } };
    const moved = updateNodeInWorkflow(wf, "pick", { ...wf.nodes!.pick, stage: "print" });
    expect(moved.stages?.ask).toMatchObject({ inputs: [], outputs: [] });
    const merged = deleteStageFromWorkflow(wf, BASE_LAYOUT, "ask", { reassignToStageId: "print" }).workflow;
    expect(merged.stages?.ask).toBeUndefined();
    for (const result of [moved, merged]) {
      expect(result.nodes?.pick.stage).toBe("print");
      expect(result.stages?.print).toMatchObject({ inputs: [duplicate], outputs: [first, featured] });
    }
  });
});
