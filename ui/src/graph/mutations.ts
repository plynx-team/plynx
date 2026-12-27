import type {
  NodePosition,
  NodeSpec,
  OpEntry,
  Stage,
  Workflow,
  WorkflowLayout,
} from "../api/types.gen";
import {
  computeDagrePositions,
  DEFAULT_STAGE_ID,
  DEFAULT_STAGE_TITLE,
  getOrderedStageIds,
  STAGE_PAD_TOP,
  STAGE_PAD_X,
} from "./layout";
import { extractNodeRef } from "./types";
import { validateStageOrder } from "./validation";

export function toSnakeCaseId(raw: string): string {
  const withUnderscores = raw
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .toLowerCase()
    .replace(/^_+|_+$/g, "");
  if (!withUnderscores) return "node";
  if (/^[a-z]/.test(withUnderscores)) return withUnderscores;
  return `n_${withUnderscores}`;
}

export function generateNodeId(
  baseName: string,
  existingIds: Iterable<string>,
): string {
  const existing = new Set(existingIds);
  const base = toSnakeCaseId(baseName);
  if (!existing.has(base)) {
    return base;
  }
  let suffix = 2;
  while (existing.has(`${base}_${suffix}`)) {
    suffix += 1;
  }
  return `${base}_${suffix}`;
}

export function generateStageId(
  baseName: string,
  existingIds: Iterable<string>,
): string {
  const existing = new Set(existingIds);
  const base = toSnakeCaseId(baseName);
  if (!existing.has(base)) {
    return base;
  }
  let suffix = 2;
  while (existing.has(`${base}_${suffix}`)) {
    suffix += 1;
  }
  return `${base}_${suffix}`;
}

export function ensureLayout(
  workflow: Workflow,
  layout: WorkflowLayout | null | undefined,
  opsMap: Record<string, OpEntry> = {},
): WorkflowLayout {
  const dagrePositions = computeDagrePositions(workflow, opsMap);
  const nodes: Record<string, NodePosition> = {};
  for (const nodeId of Object.keys(workflow.nodes ?? {})) {
    const existing = layout?.nodes?.[nodeId];
    if (existing && typeof existing.x === "number" && typeof existing.y === "number") {
      nodes[nodeId] = { x: existing.x, y: existing.y };
    } else {
      nodes[nodeId] = dagrePositions[nodeId] ?? { x: STAGE_PAD_X, y: STAGE_PAD_TOP };
    }
  }
  return {
    schema: 1,
    nodes,
    ...(layout?.stage_positions && { stage_positions: layout.stage_positions }),
    viewport: layout?.viewport
      ? { ...layout.viewport }
      : { x: 0, y: 0, zoom: 1 },
  };
}

export function addNodeToWorkflow(
  workflow: Workflow,
  layout: WorkflowLayout | null | undefined,
  op: OpEntry,
  options: {
    stageId?: string;
    position?: NodePosition;
    opsMap?: Record<string, OpEntry>;
  } = {},
): {
  workflow: Workflow;
  layout: WorkflowLayout;
  nodeId: string;
} {
  const opsMap = options.opsMap ?? {};
  const existingNodes = workflow.nodes ?? {};
  const orderedStages = getOrderedStageIds(workflow);
  const targetStage =
    options.stageId ||
    orderedStages[orderedStages.length - 1] ||
    DEFAULT_STAGE_ID;

  const nodeId = generateNodeId(op.name, Object.keys(existingNodes));
  const newSpec: NodeSpec = {
    op: op.id,
    title: op.title || op.name,
    stage: targetStage,
    inputs: {},
  };

  const baseLayout = ensureLayout(workflow, layout, opsMap);

  let pos: NodePosition;
  if (options.position) {
    pos = {
      x: Math.round(options.position.x),
      y: Math.round(options.position.y),
    };
  } else {
    // Place below the lowest node currently in targetStage, or compute via Dagre
    const stagePosition = baseLayout.stage_positions?.[targetStage];
    const sameStagePositions = Object.entries(existingNodes)
      .filter(([, spec]) => (spec.stage || DEFAULT_STAGE_ID) === targetStage)
      .map(([id]) => baseLayout.nodes[id])
      .filter((p): p is NodePosition => Boolean(p));

    if (sameStagePositions.length > 0) {
      const minX = Math.min(...sameStagePositions.map((p) => p.x));
      const maxY = Math.max(...sameStagePositions.map((p) => p.y));
      pos = { x: Math.round(minX), y: Math.round(maxY + 150) };
    } else if (stagePosition) {
      pos = { x: stagePosition.x + STAGE_PAD_X, y: stagePosition.y + STAGE_PAD_TOP };
    } else {
      const nextWfPreview: Workflow = {
        ...workflow,
        nodes: { ...existingNodes, [nodeId]: newSpec },
      };
      const computed = computeDagrePositions(nextWfPreview, {
        ...opsMap,
        [op.id]: op,
      });
      pos = computed[nodeId] ?? { x: STAGE_PAD_X, y: STAGE_PAD_TOP };
    }
  }

  const nextStages = { ...(workflow.stages ?? {}) };
  if (!nextStages[targetStage]) {
    nextStages[targetStage] = {
      title: targetStage === DEFAULT_STAGE_ID ? "Workflow" : targetStage,
      require_approval: false,
    };
  }

  const nextWorkflow: Workflow = {
    ...workflow,
    stages: nextStages,
    nodes: {
      ...existingNodes,
      [nodeId]: newSpec,
    },
  };

  const nextLayout: WorkflowLayout = {
    ...baseLayout,
    nodes: {
      ...baseLayout.nodes,
      [nodeId]: pos,
    },
    viewport: baseLayout.viewport ? { ...baseLayout.viewport } : undefined,
  };

  return { workflow: nextWorkflow, layout: nextLayout, nodeId };
}

export function duplicateNodeInWorkflow(
  workflow: Workflow,
  layout: WorkflowLayout | null | undefined,
  sourceNodeId: string,
  opsMap: Record<string, OpEntry> = {},
): {
  workflow: Workflow;
  layout: WorkflowLayout;
  nodeId: string;
} | null {
  const existingNodes = workflow.nodes ?? {};
  const sourceSpec = existingNodes[sourceNodeId];
  if (!sourceSpec) return null;

  const baseLayout = ensureLayout(workflow, layout, opsMap);
  const nodeId = generateNodeId(`${sourceNodeId}_copy`, Object.keys(existingNodes));

  const clonedInputs: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(sourceSpec.inputs ?? {})) {
    if (v !== null && typeof v === "object") {
      clonedInputs[k] = JSON.parse(JSON.stringify(v)) as unknown;
    } else {
      clonedInputs[k] = v;
    }
  }

  const clonedSpec: NodeSpec = {
    op: sourceSpec.op,
    title: sourceSpec.title ? `${sourceSpec.title} (copy)` : null,
    stage: sourceSpec.stage || DEFAULT_STAGE_ID,
    inputs: clonedInputs,
  };

  const sourcePos = baseLayout.nodes[sourceNodeId] ?? {
    x: STAGE_PAD_X,
    y: STAGE_PAD_TOP,
  };

  const nextWorkflow: Workflow = {
    ...workflow,
    nodes: {
      ...existingNodes,
      [nodeId]: clonedSpec,
    },
  };

  const nextLayout: WorkflowLayout = {
    ...baseLayout,
    nodes: {
      ...baseLayout.nodes,
      [nodeId]: {
        x: Math.round(sourcePos.x + 40),
        y: Math.round(sourcePos.y + 140),
      },
    },
    viewport: baseLayout.viewport ? { ...baseLayout.viewport } : undefined,
  };

  return { workflow: nextWorkflow, layout: nextLayout, nodeId };
}

type PortDirection = "input" | "output";

export function toggleStagePortInWorkflow(
  workflow: Workflow, nodeId: string, portName: string,
  direction: PortDirection, defaultLabel?: string,
): Workflow {
  const node = workflow.nodes?.[nodeId];
  if (!node || (direction === "input" && extractNodeRef(node.inputs?.[portName]))) return workflow;

  const stageId = node.stage || DEFAULT_STAGE_ID;
  const stage = workflow.stages?.[stageId] ?? {
    title: stageId === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : stageId,
  };
  const key = direction === "input" ? "inputs" : "outputs";
  const fields = stage[key] ?? [];
  const ref = `$${nodeId}.${portName}`;
  const pinned = fields.some(field => field.ref === ref);
  const updated = pinned
    ? fields.filter(field => field.ref !== ref)
    : [...fields, { ref, label: defaultLabel || portName }];
  const stages = { ...workflow.stages, [stageId]: { ...stage, [key]: updated } };
  return { ...workflow, stages };
}

export function updateStageFieldLabelInWorkflow(
  workflow: Workflow, stageId: string, direction: PortDirection, ref: string, label: string,
): Workflow {
  const stage = workflow.stages?.[stageId];
  const key = direction === "input" ? "inputs" : "outputs";
  const fields = stage?.[key];
  if (!fields?.some(field => field.ref === ref)) return workflow;
  const updated = fields.map(field => field.ref === ref ? { ...field, label: label.trim() || null } : field);
  return { ...workflow, stages: { ...workflow.stages, [stageId]: { ...stage, [key]: updated } } };
}

// Move matching declarations in their authored order. Omit the destination to remove them.
function moveStageFields(
  stages: Record<string, Stage>, source: Stage, matches: (ref: string) => boolean,
  sourceId?: string, destinationId?: string,
) {
  for (const key of ["inputs", "outputs"] as const) {
    const fields = source[key] ?? [];
    const moved = fields.filter(field => matches(field.ref));
    if (!moved.length) continue;
    if (sourceId !== undefined) {
      stages[sourceId] = { ...stages[sourceId], [key]: fields.filter(field => !matches(field.ref)) };
    }
    if (destinationId !== undefined) {
      const destination = stages[destinationId];
      const merged = [...(destination?.[key] ?? [])];
      for (const field of moved) {
        if (!merged.some(existing => existing.ref === field.ref)) merged.push(field);
      }
      stages[destinationId] = { ...destination, [key]: merged };
    }
  }
}

export function updateNodeInWorkflow(workflow: Workflow, nodeId: string, node: NodeSpec): Workflow {
  const previous = workflow.nodes?.[nodeId];
  if (!previous) return workflow;
  const next = { ...workflow, nodes: { ...workflow.nodes, [nodeId]: node } };
  const sourceId = previous.stage || DEFAULT_STAGE_ID;
  const destinationId = node.stage || DEFAULT_STAGE_ID;
  const prefix = `$${nodeId}.`;
  const source = workflow.stages?.[sourceId];
  const stages = { ...workflow.stages };
  if (source && sourceId !== destinationId) {
    moveStageFields(stages, source, ref => ref.startsWith(prefix), sourceId, destinationId);
  }
  const stage = stages[destinationId];
  if (stage?.inputs) {
    const inputs = stage.inputs.filter(field =>
      !field.ref.startsWith(prefix) || !extractNodeRef(node.inputs?.[field.ref.slice(prefix.length)]),
    );
    if (inputs.length !== stage.inputs.length) stages[destinationId] = { ...stage, inputs };
  }
  return workflow.stages ? { ...next, stages } : next;
}

export function deleteNodeFromWorkflow(
  workflow: Workflow,
  layout: WorkflowLayout | null | undefined,
  targetNodeId: string,
  opsMap: Record<string, OpEntry> = {},
): {
  workflow: Workflow;
  layout: WorkflowLayout;
} {
  const existingNodes = workflow.nodes ?? {};
  const baseLayout = ensureLayout(workflow, layout, opsMap);

  const nextNodes: Record<string, NodeSpec> = {};
  for (const [nodeId, spec] of Object.entries(existingNodes)) {
    if (nodeId === targetNodeId) continue;

    // Remove any input references pointing to the deleted node
    let inputsChanged = false;
    const cleanedInputs: Record<string, unknown> = {};
    for (const [portName, val] of Object.entries(spec.inputs ?? {})) {
      const ref = extractNodeRef(val);
      if (ref && ref.from_node === targetNodeId) {
        inputsChanged = true;
        continue;
      }
      cleanedInputs[portName] = val;
    }

    nextNodes[nodeId] = inputsChanged
      ? { ...spec, inputs: cleanedInputs }
      : spec;
  }

  const nextLayoutNodes = { ...baseLayout.nodes };
  delete nextLayoutNodes[targetNodeId];

  const stages = { ...workflow.stages };
  for (const [stageId, stage] of Object.entries(stages)) {
    moveStageFields(stages, stage, ref => ref.startsWith(`$${targetNodeId}.`), stageId);
    const validator = stage.validator;
    if (validator?.inputs && Object.values(validator.inputs).some((value) => extractNodeRef(value)?.from_node === targetNodeId)) {
      const inputs = Object.fromEntries(Object.entries(validator.inputs).filter(
        ([, value]) => extractNodeRef(value)?.from_node !== targetNodeId,
      ));
      stages[stageId] = { ...stages[stageId], validator: { ...validator, inputs } };
    }
  }

  return {
    workflow: {
      ...workflow,
      ...(workflow.stages && { stages }),
      nodes: nextNodes,
    },
    layout: {
      ...baseLayout,
      nodes: nextLayoutNodes,
      viewport: baseLayout.viewport ? { ...baseLayout.viewport } : undefined,
    },
  };
}

export function connectEdgeInWorkflow(
  workflow: Workflow,
  sourceNodeId: string,
  sourcePort: string,
  targetNodeId: string,
  targetPort: string,
): Workflow {
  const existingNodes = workflow.nodes ?? {};
  const targetSpec = existingNodes[targetNodeId];
  if (!targetSpec) return workflow;

  return updateNodeInWorkflow(workflow, targetNodeId, {
    ...targetSpec,
    inputs: {
      ...targetSpec.inputs,
      [targetPort]: { from_node: sourceNodeId, output: sourcePort },
    },
  });
}

export function disconnectEdgeInWorkflow(
  workflow: Workflow,
  targetNodeId: string,
  targetPort: string,
): Workflow {
  const existingNodes = workflow.nodes ?? {};
  const targetSpec = existingNodes[targetNodeId];
  if (!targetSpec || !targetSpec.inputs || !(targetPort in targetSpec.inputs)) {
    return workflow;
  }

  const nextInputs = { ...targetSpec.inputs };
  delete nextInputs[targetPort];

  return {
    ...workflow,
    nodes: {
      ...existingNodes,
      [targetNodeId]: {
        ...targetSpec,
        inputs: nextInputs,
      },
    },
  };
}

/**
 * Prepare a workflow for ``PUT /api/v1/workflows/{path}``:
 * escape literal string inputs that begin with ``$`` as ``$$`` per PROTOCOL.md section 2,
 * while preserving ``NodeRef`` objects untouched.
 */
export function prepareWorkflowForSave(workflow: Workflow): Workflow {
  const nextNodes: Record<string, NodeSpec> = {};
  for (const [nodeId, spec] of Object.entries(workflow.nodes ?? {})) {
    const nextInputs: Record<string, unknown> = {};
    for (const [port, val] of Object.entries(spec.inputs ?? {})) {
      if (typeof val === "string" && val.startsWith("$")) {
        nextInputs[port] = `$${val}`;
      } else {
        nextInputs[port] = val;
      }
    }
    nextNodes[nodeId] = {
      ...spec,
      inputs: nextInputs,
    };
  }
  const nextStages: Record<string, Stage> | undefined = workflow.stages
    ? Object.fromEntries(
        Object.entries(workflow.stages).map(([sid, stage]) => {
          if (!stage.validator?.inputs) {
            return [sid, stage];
          }
          const valInputs: Record<string, unknown> = {};
          for (const [port, val] of Object.entries(stage.validator.inputs)) {
            if (typeof val === "string" && val.startsWith("$")) {
              valInputs[port] = `$${val}`;
            } else {
              valInputs[port] = val;
            }
          }
          return [
            sid,
            {
              ...stage,
              validator: {
                ...stage.validator,
                inputs: valInputs,
              },
            },
          ];
        }),
      )
    : undefined;
  return {
    ...workflow,
    ...(nextStages ? { stages: nextStages } : {}),
    nodes: nextNodes,
  };
}

export function addStageToWorkflow(
  workflow: Workflow,
  rawStageId: string,
  title?: string | null,
  options: {
    requireApproval?: boolean;
    afterStageId?: string;
  } = {},
): {
  workflow: Workflow;
  stageId: string;
} {
  const existingStages = workflow.stages ?? {};
  const orderedIds = getOrderedStageIds(workflow);
  const stageId = generateStageId(rawStageId || "stage", orderedIds);
  const newStage: Stage = {
    title: title?.trim() || stageId,
    require_approval: Boolean(options.requireApproval),
  };

  const nextStages: Record<string, Stage> = {};

  if (options.afterStageId && orderedIds.includes(options.afterStageId)) {
    for (const sid of orderedIds) {
      nextStages[sid] = existingStages[sid] ?? {
        title: sid === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : sid,
        require_approval: false,
      };
      if (sid === options.afterStageId) {
        nextStages[stageId] = newStage;
      }
    }
  } else {
    for (const sid of orderedIds) {
      nextStages[sid] = existingStages[sid] ?? {
        title: sid === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : sid,
        require_approval: false,
      };
    }
    nextStages[stageId] = newStage;
  }

  return {
    workflow: {
      ...workflow,
      stages: nextStages,
    },
    stageId,
  };
}

export function deleteStageFromWorkflow(
  workflow: Workflow,
  layout: WorkflowLayout | null | undefined,
  targetStageId: string,
  options: {
    reassignToStageId?: string;
    deleteNodes?: boolean;
    opsMap?: Record<string, OpEntry>;
  } = {},
): {
  workflow: Workflow;
  layout: WorkflowLayout;
} {
  const existingStages = { ...(workflow.stages ?? {}) };
  delete existingStages[targetStageId];

  // If there are no stages left, ensure DEFAULT_STAGE_ID exists
  if (Object.keys(existingStages).length === 0) {
    existingStages[DEFAULT_STAGE_ID] = {
      title: DEFAULT_STAGE_TITLE,
      require_approval: false,
    };
  }

  let nextWf: Workflow = {
    ...workflow,
    stages: existingStages,
  };
  let nextLayout: WorkflowLayout = ensureLayout(workflow, layout, options.opsMap);
  if (nextLayout.stage_positions?.[targetStageId]) {
    nextLayout.stage_positions = { ...nextLayout.stage_positions };
    delete nextLayout.stage_positions[targetStageId];
  }

  const reassignTarget = options.reassignToStageId || DEFAULT_STAGE_ID;

  if (options.deleteNodes) {
    const nodesToDelete = Object.entries(workflow.nodes ?? {})
      .filter(([, spec]) => (spec.stage || DEFAULT_STAGE_ID) === targetStageId)
      .map(([nid]) => nid);

    for (const nid of nodesToDelete) {
      const res = deleteNodeFromWorkflow(nextWf, nextLayout, nid, options.opsMap);
      nextWf = res.workflow;
      nextLayout = res.layout;
    }
  } else {
    const nextNodes: Record<string, NodeSpec> = {};
    for (const [nid, spec] of Object.entries(nextWf.nodes ?? {})) {
      if ((spec.stage || DEFAULT_STAGE_ID) === targetStageId) {
        nextNodes[nid] = {
          ...spec,
          stage: reassignTarget,
        };
      } else {
        nextNodes[nid] = spec;
      }
    }
    const source = workflow.stages?.[targetStageId];
    if (source) {
      moveStageFields(existingStages, source, ref => {
        const parsed = extractNodeRef(ref);
        const node = parsed && workflow.nodes?.[parsed.from_node];
        return Boolean(node && (node.stage || DEFAULT_STAGE_ID) === targetStageId);
      }, undefined, reassignTarget);
    }
    nextWf = {
      ...nextWf,
      nodes: nextNodes,
    };
  }

  return { workflow: nextWf, layout: nextLayout };
}

export function updateStageInWorkflow(
  workflow: Workflow,
  stageId: string,
  updates: Stage,
): Workflow {
  const existingStages = { ...(workflow.stages ?? {}) };
  const current = existingStages[stageId] ?? {
    title: stageId === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : stageId,
    require_approval: false,
  };

  existingStages[stageId] = {
    ...current,
    ...updates,
    title: updates.title !== undefined ? (updates.title?.trim() || null) : current.title,
    require_approval:
      updates.require_approval !== undefined
        ? updates.require_approval
        : current.require_approval,
    validator:
      updates.validator !== undefined ? updates.validator : current.validator,
  };

  return {
    ...workflow,
    stages: existingStages,
  };
}

export function reorderStagesInWorkflow(
  workflow: Workflow,
  newOrder: string[],
): { success: true; workflow: Workflow } | { success: false; reason: string } {
  const check = validateStageOrder(workflow, newOrder);
  if (!check.valid) {
    return { success: false, reason: check.reason };
  }

  const existingStages = workflow.stages ?? {};
  const nextStages: Record<string, Stage> = {};
  for (const sid of newOrder) {
    nextStages[sid] = existingStages[sid] ?? {
      title: sid === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : sid,
      require_approval: false,
    };
  }

  return {
    success: true,
    workflow: {
      ...workflow,
      stages: nextStages,
    },
  };
}

