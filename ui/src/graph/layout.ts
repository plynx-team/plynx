import dagre from "@dagrejs/dagre";
import type { Edge } from "@xyflow/react";
import type {
  InputPortSpec,
  NodePosition,
  NodeRunState,
  NodeSpec,
  OpEntry,
  OutputPortSpec,
  RunState,
  Stage,
  Workflow,
  WorkflowLayout,
} from "../api/types.gen";
import { getPortIconColor } from "../components/FeatherIcon";
import { includeRecordedPorts, recordedInputSource } from "./recordedPorts";
import type { WorkflowRunDiff } from "./runDiff";
import {
  extractNodeRef,
  inputHandleId,
  isStageValidatorNodeId,
  outputHandleId,
  stageGroupId,
  stageValidatorNodeId,
  type GraphNode,
  type StageGroupGraphNode,
  type WorkflowGraphNode,
} from "./types";

export type RunLayoutMode = "original" | "relayout";

export const NODE_WIDTH = 260;
export const STAGE_PAD_X = 32;
export const STAGE_PAD_TOP = 48;
export const STAGE_PAD_BOTTOM = 52;
export const STAGE_GAP_X = 80;
export const EMPTY_STAGE_WIDTH = NODE_WIDTH + STAGE_PAD_X * 2;
export const EMPTY_STAGE_HEIGHT = 150;

export const DEFAULT_STAGE_ID = "main";
export const DEFAULT_STAGE_TITLE = "Workflow";

export function getOrderedStageIds(workflow: Workflow): Array<string> {
  const ordered: Array<string> = [];
  const seen = new Set<string>();

  if (workflow.stages) {
    for (const stageId of Object.keys(workflow.stages)) {
      if (!seen.has(stageId)) {
        seen.add(stageId);
        ordered.push(stageId);
      }
    }
  }

  if (workflow.nodes) {
    for (const node of Object.values(workflow.nodes)) {
      const stageId = node.stage || DEFAULT_STAGE_ID;
      if (!seen.has(stageId)) {
        seen.add(stageId);
        ordered.push(stageId);
      }
    }
  }

  if (ordered.length === 0) {
    ordered.push(DEFAULT_STAGE_ID);
  }

  return ordered;
}

export function resolveNodePorts(
  nodeId: string,
  spec: NodeSpec,
  workflow: Workflow,
  opEntry?: OpEntry,
): {
  inputs: Array<InputPortSpec>;
  outputs: Array<OutputPortSpec>;
} {
  if (opEntry) {
    const inputs = [...opEntry.inputs];
    if (opEntry.allow_extra_inputs && spec.inputs) {
      const declared = new Set(inputs.map((p) => p.name));
      for (const name of Object.keys(spec.inputs)) {
        if (!declared.has(name)) {
          const extraType = opEntry.extra_inputs_type;
          inputs.push({
            name,
            type: extraType?.type ?? "str",
            media: extraType?.media ?? null,
            options: extraType?.options ?? null,
            min: extraType?.min ?? null,
            max: extraType?.max ?? null,
            step: extraType?.step ?? null,
            nullable: extraType?.nullable ?? false,
            required: false,
            default: null,
            description: extraType?.description ?? null,
          });
        }
      }
    }
    return {
      inputs,
      outputs: [...opEntry.outputs],
    };
  }

  // Fallback when op registry entry is unavailable: infer ports from workflow references & inputs
  const inputs: Array<InputPortSpec> = Object.keys(spec.inputs ?? {}).map(
    (name) => ({
      name,
      type: "str",
      media: null,
      options: null,
      min: null,
      max: null,
      step: null,
      nullable: false,
      required: false,
      default: null,
    }),
  );

  const outputNames = new Set<string>();
  for (const otherSpec of Object.values(workflow.nodes ?? {})) {
    for (const val of Object.values(otherSpec.inputs ?? {})) {
      const ref = extractNodeRef(val);
      if (ref && ref.from_node === nodeId) {
        outputNames.add(ref.output);
      }
    }
  }

  const outputs: Array<OutputPortSpec> = Array.from(outputNames).map((name) => ({
    name,
    type: "str",
    media: null,
  }));

  return { inputs, outputs };
}

export function estimateNodeDimensions(
  inputsCount: number,
  outputsCount: number,
  unwiredCount: number = 0,
  unwiredPorts?: Array<{ type?: string; value?: unknown; multiline?: boolean }>,
): { width: number; height: number } {
  const socketRows = Math.max(inputsCount, outputsCount);
  const headerHeight = 28;
  const socketsHeight = socketRows > 0 ? 18 + socketRows * 24 : 0;
  
  // Calculate widgets height dynamically: multiline/JSON textareas take ~84px each, single-line pills take ~28px
  let widgetsHeight = 0;
  if (unwiredPorts && unwiredPorts.length > 0) {
    widgetsHeight = 8;
    for (const p of unwiredPorts) {
      const isJson = p.type === "json";
      const hasNewlines = typeof p.value === "string" && p.value.includes("\n");
      const isMultiline = p.multiline || isJson || hasNewlines;
      widgetsHeight += isMultiline ? 84 : 28;
    }
  } else if (unwiredCount > 0) {
    widgetsHeight = 8 + unwiredCount * 28;
  }

  const border = 4;
  const height = headerHeight + socketsHeight + widgetsHeight + border;
  return {
    width: NODE_WIDTH,
    height: Math.max(height, 56),
  };
}

export function computeDagrePositions(
  workflow: Workflow,
  opsMap: Record<string, OpEntry> = {},
  measuredDimensions?: Record<string, { width: number; height: number }>,
): Record<string, NodePosition> {
  const nodesDef = workflow.nodes ?? {};
  const stageIds = getOrderedStageIds(workflow);
  const nodesByStage: Record<string, Array<string>> = {};
  for (const sid of stageIds) {
    nodesByStage[sid] = [];
  }
  for (const [nodeId, spec] of Object.entries(nodesDef)) {
    const sid = spec.stage || DEFAULT_STAGE_ID;
    if (!nodesByStage[sid]) {
      nodesByStage[sid] = [];
    }
    nodesByStage[sid].push(nodeId);
  }

  const positions: Record<string, NodePosition> = {};
  let stageOffsetX = STAGE_PAD_X;

  for (const sid of stageIds) {
    const memberIds = nodesByStage[sid] ?? [];
    if (memberIds.length === 0) {
      stageOffsetX += EMPTY_STAGE_WIDTH + STAGE_GAP_X;
      continue;
    }

    const g = new dagre.graphlib.Graph();
    g.setDefaultEdgeLabel(() => ({}));
    g.setGraph({
      rankdir: "LR",
      nodesep: 36,
      ranksep: 72,
      marginx: 0,
      marginy: 0,
    });

    const memberSet = new Set(memberIds);
    const dimsMap: Record<string, { width: number; height: number }> = {};

    for (const nodeId of memberIds) {
      const spec = nodesDef[nodeId];
      const ports = resolveNodePorts(nodeId, spec, workflow, opsMap[spec.op]);
      const unwired = ports.inputs.filter(
        (p) => !extractNodeRef(spec.inputs?.[p.name]),
      );
      const measured = measuredDimensions?.[nodeId];
      let dims: { width: number; height: number };
      if (measured?.height && measured.height > 0 && measured?.width && measured.width > 0) {
        dims = { width: measured.width, height: measured.height };
      } else {
        const unwiredInfo = unwired.map((p) => ({
          type: p.type,
          value: spec.inputs?.[p.name],
          multiline: p.type === "json",
        }));
        dims = estimateNodeDimensions(
          ports.inputs.length,
          ports.outputs.length,
          unwired.length,
          unwiredInfo,
        );
      }
      dimsMap[nodeId] = dims;
      g.setNode(nodeId, { width: dims.width, height: dims.height });
    }

    // Add intra-stage edges to Dagre
    for (const nodeId of memberIds) {
      const spec = nodesDef[nodeId];
      for (const val of Object.values(spec.inputs ?? {})) {
        const ref = extractNodeRef(val);
        if (ref && memberSet.has(ref.from_node) && ref.from_node !== nodeId) {
          g.setEdge(ref.from_node, nodeId);
        }
      }
    }

    dagre.layout(g);

    let minX = Infinity;
    let minY = Infinity;
    let maxRight = -Infinity;

    for (const nodeId of memberIds) {
      const layoutNode = g.node(nodeId);
      const dims = dimsMap[nodeId];
      const left = layoutNode.x - dims.width / 2;
      const top = layoutNode.y - dims.height / 2;
      if (left < minX) minX = left;
      if (top < minY) minY = top;
      if (left + dims.width > maxRight) maxRight = left + dims.width;
    }

    const normMinX = Number.isFinite(minX) ? minX : 0;
    const normMinY = Number.isFinite(minY) ? minY : 0;
    const stageContentWidth = Number.isFinite(maxRight)
      ? Math.max(maxRight - normMinX, NODE_WIDTH)
      : NODE_WIDTH;

    for (const nodeId of memberIds) {
      const layoutNode = g.node(nodeId);
      const dims = dimsMap[nodeId];
      const left = layoutNode.x - dims.width / 2 - normMinX;
      const top = layoutNode.y - dims.height / 2 - normMinY;
      positions[nodeId] = {
        x: Math.round(stageOffsetX + left),
        y: Math.round(STAGE_PAD_TOP + top),
      };
    }

    stageOffsetX += stageContentWidth + STAGE_PAD_X * 2 + STAGE_GAP_X;
  }

  return positions;
}

export interface BuildGraphOptions {
  layout?: WorkflowLayout | null;
  runLayoutMode?: RunLayoutMode;
  opsMap?: Record<string, OpEntry>;
  runState?: RunState | null;
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  readOnly?: boolean;
  onLiteralChange?: (nodeId: string, portName: string, value: unknown) => void;
  onPreviewOutput?: (nodeId: string, output: OutputPortSpec) => void;
  measuredDimensions?: Record<string, { width: number; height: number }>;
  selectedStageId?: string;
  onSelectStage?: (stageId: string) => void;
  onSelectValidator?: (stageId: string, validatorNodeId: string) => void;
  onDeleteStage?: (stageId: string) => void;
}

export interface BuiltGraphElements {
  nodes: Array<GraphNode>;
  edges: Array<Edge>;
  absolutePositions: Record<string, NodePosition>;
  stageGroupPositions: Record<string, NodePosition>;
}

function autoPlaceInjectedNodes(
  nodesDef: Record<string, NodeSpec>,
  savedPositions: Record<string, NodePosition>,
  dagrePositions: Record<string, NodePosition>,
): Record<string, NodePosition> {
  const result: Record<string, NodePosition> = { ...savedPositions };
  const unpositioned = Object.keys(nodesDef).filter((id) => !result[id]);
  if (unpositioned.length === 0) {
    return result;
  }

  // Build reverse downstream adjacency
  const downstreams: Record<string, Array<string>> = {};
  for (const [dstId, spec] of Object.entries(nodesDef)) {
    for (const val of Object.values(spec.inputs ?? {})) {
      const ref = extractNodeRef(val);
      if (ref && nodesDef[ref.from_node]) {
        if (!downstreams[ref.from_node]) {
          downstreams[ref.from_node] = [];
        }
        downstreams[ref.from_node].push(dstId);
      }
    }
  }

  // Iteratively place unpositioned nodes between positioned upstream U and downstream V
  let placedInPass = true;
  let slotIndex = 0;
  while (placedInPass) {
    placedInPass = false;
    for (const nid of unpositioned) {
      if (result[nid]) continue;
      const spec = nodesDef[nid];
      const stageId = spec.stage || DEFAULT_STAGE_ID;
      const upstreamCoords: Array<NodePosition> = [];
      const sameStageUpCoords: Array<NodePosition> = [];
      for (const val of Object.values(spec.inputs ?? {})) {
        const ref = extractNodeRef(val);
        if (ref && result[ref.from_node]) {
          upstreamCoords.push(result[ref.from_node]);
          if ((nodesDef[ref.from_node]?.stage || DEFAULT_STAGE_ID) === stageId) {
            sameStageUpCoords.push(result[ref.from_node]);
          }
        }
      }

      const downstreamCoords: Array<NodePosition> = [];
      const sameStageDownCoords: Array<NodePosition> = [];
      for (const dstId of downstreams[nid] ?? []) {
        if (result[dstId]) {
          downstreamCoords.push(result[dstId]);
          if ((nodesDef[dstId]?.stage || DEFAULT_STAGE_ID) === stageId) {
            sameStageDownCoords.push(result[dstId]);
          }
        }
      }

      const effUp = sameStageUpCoords.length > 0 ? sameStageUpCoords : upstreamCoords;
      const effDown =
        sameStageDownCoords.length > 0 ? sameStageDownCoords : downstreamCoords;

      let candidate: NodePosition | null = null;
      if (effUp.length > 0 && effDown.length > 0) {
        const avgUx = effUp.reduce((s, p) => s + p.x, 0) / effUp.length;
        const avgUy = effUp.reduce((s, p) => s + p.y, 0) / effUp.length;
        const avgVx = effDown.reduce((s, p) => s + p.x, 0) / effDown.length;
        const avgVy = effDown.reduce((s, p) => s + p.y, 0) / effDown.length;
        candidate = {
          x: Math.round((avgUx + avgVx) / 2),
          y: Math.round((avgUy + avgVy) / 2),
        };
      } else if (sameStageUpCoords.length > 0) {
        const avgUx =
          sameStageUpCoords.reduce((s, p) => s + p.x, 0) / sameStageUpCoords.length;
        const avgUy =
          sameStageUpCoords.reduce((s, p) => s + p.y, 0) / sameStageUpCoords.length;
        candidate = {
          x: Math.round(avgUx + NODE_WIDTH + 60),
          y: Math.round(avgUy),
        };
      } else if (sameStageDownCoords.length > 0) {
        const avgVx =
          sameStageDownCoords.reduce((s, p) => s + p.x, 0) /
          sameStageDownCoords.length;
        const avgVy =
          sameStageDownCoords.reduce((s, p) => s + p.y, 0) /
          sameStageDownCoords.length;
        candidate = {
          x: Math.round(avgVx - NODE_WIDTH - 60),
          y: Math.round(avgVy),
        };
      }

      if (candidate) {
        // Avoid exact overlap with already positioned nodes
        while (
          Object.values(result).some(
            (existing) =>
              Math.abs(existing.x - candidate!.x) < 120 &&
              Math.abs(existing.y - candidate!.y) < 90,
          )
        ) {
          candidate = { x: candidate.x, y: candidate.y + 130 };
        }
        result[nid] = candidate;
        slotIndex += 1;
        placedInPass = true;
      }
    }
  }

  for (const nid of unpositioned) {
    if (!result[nid]) {
      result[nid] = dagrePositions[nid] ?? {
        x: STAGE_PAD_X,
        y: STAGE_PAD_TOP + slotIndex * 130,
      };
      slotIndex += 1;
    }
  }
  return result;
}

export function buildGraphElements(
  workflow: Workflow,
  options: BuildGraphOptions = {},
): BuiltGraphElements {
  const {
    layout = null,
    runLayoutMode = "original",
    opsMap = {},
    runState = null,
    runDiff = null,
    selectedNodeId,
    readOnly = true,
    onLiteralChange,
    onPreviewOutput,
  } = options;

  const nodesDef: Record<string, NodeSpec> = { ...(workflow.nodes ?? {}) };
  if (runState?.workflow_snapshot?.nodes) {
    for (const [snapId, snapNode] of Object.entries(
      runState.workflow_snapshot.nodes,
    )) {
      if (!nodesDef[snapId]) {
        nodesDef[snapId] = snapNode;
      }
    }
  }
  if (runState?.nodes) {
    for (const nodeId of Object.keys(runState.nodes)) {
      if (isStageValidatorNodeId(nodeId)) {
        continue;
      }
      if (!nodesDef[nodeId]) {
        nodesDef[nodeId] = {
          op: runDiff?.nodes?.[nodeId]?.runOp || "unknown",
          stage: DEFAULT_STAGE_ID,
          inputs: {},
        };
      }
    }
  }
  if (runDiff?.nodes) {
    for (const [nodeId, diff] of Object.entries(runDiff.nodes)) {
      if (isStageValidatorNodeId(nodeId)) {
        continue;
      }
      if (!nodesDef[nodeId] && diff.status === "new_in_run") {
        nodesDef[nodeId] = {
          op: diff.runOp || "unknown",
          stage: DEFAULT_STAGE_ID,
          inputs: {},
        };
      }
    }
  }

  const stagesDef: Record<string, Stage> = {
    ...(runState?.workflow_snapshot?.stages ?? {}),
    ...(workflow.stages ?? {}),
  };
  const stageIds = [...getOrderedStageIds(workflow)];
  for (const spec of Object.values(nodesDef)) {
    const sid = spec.stage || DEFAULT_STAGE_ID;
    if (!stagesDef[sid]) {
      stagesDef[sid] = { title: sid, require_approval: false };
    }
    if (!stageIds.includes(sid)) {
      stageIds.push(sid);
    }
  }

  const effectiveWf: Workflow = {
    ...workflow,
    nodes: nodesDef,
    stages: stagesDef,
  };

  const forceFullDagre = runLayoutMode === "relayout";

  // Only run Dagre layout when forceFullDagre is set or at least one node lacks saved coordinates
  const needsDagre =
    forceFullDagre ||
    Object.keys(nodesDef).some((nodeId) => {
      const saved =
        layout?.nodes?.[nodeId] ?? runState?.layout_snapshot?.nodes?.[nodeId];
      return !(saved && typeof saved.x === "number" && typeof saved.y === "number");
    });

  const dagrePositions = needsDagre
    ? computeDagrePositions(effectiveWf, opsMap, options.measuredDimensions)
    : {};

  let absolutePositions: Record<string, NodePosition>;
  if (forceFullDagre) {
    absolutePositions = {};
    for (const nodeId of Object.keys(nodesDef)) {
      absolutePositions[nodeId] = dagrePositions[nodeId] ?? {
        x: STAGE_PAD_X,
        y: STAGE_PAD_TOP,
      };
    }
  } else {
    const savedMap: Record<string, NodePosition> = {};
    for (const nodeId of Object.keys(nodesDef)) {
      const saved =
        layout?.nodes?.[nodeId] ?? runState?.layout_snapshot?.nodes?.[nodeId];
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        savedMap[nodeId] = { x: saved.x, y: saved.y };
      }
    }
    if (Object.keys(savedMap).length > 0) {
      absolutePositions = autoPlaceInjectedNodes(
        nodesDef,
        savedMap,
        dagrePositions,
      );
    } else {
      absolutePositions = {};
      for (const nodeId of Object.keys(nodesDef)) {
        absolutePositions[nodeId] = dagrePositions[nodeId] ?? {
          x: STAGE_PAD_X,
          y: STAGE_PAD_TOP,
        };
      }
    }
  }

  const nodesByStage: Record<string, Array<string>> = {};
  for (const sid of stageIds) {
    nodesByStage[sid] = [];
  }
  for (const [nodeId, spec] of Object.entries(nodesDef)) {
    const sid = spec.stage || DEFAULT_STAGE_ID;
    if (!nodesByStage[sid]) {
      nodesByStage[sid] = [];
    }
    nodesByStage[sid].push(nodeId);
  }

  const stageNodes: Array<StageGroupGraphNode> = [];
  const childNodes: Array<WorkflowGraphNode> = [];
  const stageGroupPositions: Record<string, NodePosition> = {};

  let emptyStageCursorX = 0;


  for (const sid of stageIds) {
    const memberIds = nodesByStage[sid] ?? [];
    const stageSpec = stagesDef[sid];
    const validatorSpec = stageSpec?.validator ?? null;
    const showFrame = !readOnly || sid !== DEFAULT_STAGE_ID || Boolean(validatorSpec) ||
      (stageIds.length > 1 && (!runState || Boolean(
        stageSpec?.require_approval || stageSpec?.inputs?.length || stageSpec?.outputs?.length ||
        (stageSpec?.title && stageSpec.title !== DEFAULT_STAGE_TITLE && stageSpec.title !== DEFAULT_STAGE_ID),
      )));
    const reviewedFields = [
      ...(runState?.decisions ?? []).filter(decision => decision.kind === "input" && decision.stage_id === sid)
        .flatMap(decision => decision.fields),
      ...(runState?.stage_gates[sid]?.fields ?? []),
    ];
    const valNodeId = stageValidatorNodeId(sid);
    const validatorState = validatorSpec
      ? runState?.nodes?.[valNodeId]
      : undefined;
    const validatorHasOpenPatch = Boolean(
      validatorSpec &&
        runState?.checkpoints?.some(
          (cp) => cp.node_id === valNodeId && !cp.answered_at && cp.graph_patch,
        ),
    );
    const validatorAppliedPatch = Boolean(
      validatorSpec &&
        Object.values(nodesDef).some(
          (n) => n.meta?.injected_by === valNodeId,
        ),
    );
    const title =
      stageSpec?.title ||
      (sid === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : sid);
    const requireApproval = Boolean(stageSpec?.require_approval);
    const gateState = runState?.stage_gates?.[sid];
    const extraValidatorPad = validatorSpec ? 30 : 0;

    let groupX: number;
    let groupY: number;
    let groupWidth: number;
    let groupHeight: number;

    if (memberIds.length === 0) {
      const savedPosition = !forceFullDagre
        ? layout?.stage_positions?.[sid] ?? runState?.layout_snapshot?.stage_positions?.[sid]
        : undefined;
      groupX = savedPosition?.x ?? emptyStageCursorX;
      groupY = savedPosition?.y ?? 0;
      groupWidth = EMPTY_STAGE_WIDTH;
      groupHeight = EMPTY_STAGE_HEIGHT + extraValidatorPad;
      emptyStageCursorX = groupX + groupWidth + STAGE_GAP_X;
    } else {
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;

      for (const nodeId of memberIds) {
        const spec = nodesDef[nodeId];
        const pos = absolutePositions[nodeId];
        const ports = resolveNodePorts(nodeId, spec, effectiveWf, opsMap[spec.op]);
        const unwiredCount = ports.inputs.filter(
          (p) => !extractNodeRef(spec.inputs?.[p.name]),
        ).length;
        const dims = estimateNodeDimensions(
          ports.inputs.length,
          ports.outputs.length,
          unwiredCount,
        );
        const measured = options.measuredDimensions?.[nodeId];
        const nodeWidth =
          measured?.width && measured.width > 0 ? measured.width : dims.width;
        const nodeHeight =
          measured?.height && measured.height > 0 ? measured.height : dims.height;

        if (pos.x < minX) minX = pos.x;
        if (pos.y < minY) minY = pos.y;
        if (pos.x + nodeWidth > maxX) maxX = pos.x + nodeWidth;
        if (pos.y + nodeHeight > maxY) maxY = pos.y + nodeHeight;
      }

      groupX = Math.round(minX - STAGE_PAD_X);
      groupY = Math.round(minY - STAGE_PAD_TOP);
      groupWidth = Math.round(maxX - minX + STAGE_PAD_X * 2);
      groupHeight = Math.round(
        maxY - minY + STAGE_PAD_TOP + STAGE_PAD_BOTTOM + extraValidatorPad,
      );
      emptyStageCursorX = Math.max(emptyStageCursorX, groupX + groupWidth + STAGE_GAP_X);
    }

    const groupId = stageGroupId(sid);
    stageGroupPositions[sid] = showFrame ? { x: groupX, y: groupY } : { x: 0, y: 0 };

    if (showFrame) {
      stageNodes.push({
        id: groupId,
        type: "stageGroup",
        position: { x: groupX, y: groupY },
        style: {
          width: groupWidth,
          height: groupHeight,
          zIndex: -1,
        },
        draggable: !readOnly && memberIds.length > 0,
        dragHandle: ".stage-drag-handle",
        selectable: false,
        focusable: false,
        data: {
          stageId: sid,
          title,
          requireApproval,
          gateState,
          validator: validatorSpec,
          validatorTitle: validatorSpec
            ? opsMap[validatorSpec.op]?.title || validatorSpec.op
            : undefined,
          validatorState,
          validatorHasOpenPatch,
          validatorAppliedPatch,
          nodeCount: memberIds.length,
          isSelected: options.selectedStageId === sid,
          isValidatorSelected: selectedNodeId === valNodeId,
          onSelectStage: options.onSelectStage,
          onSelectValidator: options.onSelectValidator,
          onDeleteStage: options.onDeleteStage,
        },
      });
    }

    for (const nodeId of memberIds) {
      const spec = nodesDef[nodeId];
      const opEntry = opsMap[spec.op];
      const ports = resolveNodePorts(nodeId, spec, effectiveWf, opEntry);
      const nodeState: NodeRunState | undefined = runState?.nodes?.[nodeId];
      const absPos = absolutePositions[nodeId];
      const isSnapshotOnly = !workflow.nodes?.[nodeId];

      const records = runState && (readOnly || isSnapshotOnly) ? runState.recorded_ports?.filter(p => p.node_id === nodeId) ?? [] : undefined;
      if (records) includeRecordedPorts(ports, records);
      for (const field of reviewedFields) {
        if (field.node_id === nodeId && !ports.inputs.some(port => port.name === field.name)) {
          ports.inputs.push(field);
        }
      }
      const defaultRunInputs = records?.filter(record => {
        if (record.direction !== "input" || record.status === "unavailable" || !runState) return false;
        const agentConfig = Boolean(opEntry?.agent_role) && ["provider", "model"].includes(record.port);
        return recordedInputSource(runState, record, spec.inputs?.[record.port], agentConfig) === "default";
      }).map(record => record.port);
      const stageInputs = Object.fromEntries(ports.inputs.flatMap(port => {
        const ref = `$${nodeId}.${port.name}`;
        const declared = stageSpec?.inputs?.find(field => field.ref === ref);
        const reviewed = reviewedFields.find(field => field.ref === ref);
        return declared || reviewed
          ? [[port.name, declared?.label ?? reviewed?.label ?? port.name]]
          : [];
      }));
      const stageOutputs = Object.fromEntries(ports.outputs.flatMap(port => {
        const declared = stageSpec?.outputs?.find(field => field.ref === `$${nodeId}.${port.name}`);
        return declared ? [[port.name, declared.label ?? port.name]] : [];
      }));
      childNodes.push({
        id: nodeId,
        type: "workflowNode",
        parentId: showFrame ? groupId : undefined,
        position: !showFrame
          ? {
              x: Math.round(absPos.x),
              y: Math.round(absPos.y),
            }
          : {
              x: Math.round(absPos.x - groupX),
              y: Math.round(absPos.y - groupY),
            },
        selected: selectedNodeId === nodeId,
        draggable: !readOnly && !isSnapshotOnly,
        data: {
          nodeId,
          spec,
          opEntry,
          nodeState,
          records,
          nodeDiff: runDiff?.nodes?.[nodeId],
          inputs: ports.inputs,
          outputs: ports.outputs,
          stageInputs,
          defaultRunInputs,
          stageOutputs,
          isSelected: selectedNodeId === nodeId,
          readOnly: readOnly || isSnapshotOnly,
          onLiteralChange: isSnapshotOnly ? undefined : onLiteralChange,
          onPreviewOutput,
        },
      });
    }
  }

  // Build edges from NodeRef inputs.
  const nodePorts = new Map(childNodes.map(node => [node.id, node.data]));
  const edges: Array<Edge> = [];
  for (const [targetId, spec] of Object.entries(nodesDef)) {
    const targetState = runState?.nodes?.[targetId];
    for (const [portName, val] of Object.entries(spec.inputs ?? {})) {
      const ref = extractNodeRef(val);
      if (!ref || !nodesDef[ref.from_node]) continue;

      const sourceState = runState?.nodes?.[ref.from_node];
      const isRunning =
        sourceState?.status === "RUNNING" ||
        targetState?.status === "RUNNING" ||
        targetState?.status === "BUILDING_ENVIRONMENT";

      const srcPort = nodePorts.get(ref.from_node)?.outputs.find(port => port.name === ref.output)
        ?? nodePorts.get(targetId)?.inputs.find(port => port.name === portName);
      const portType = srcPort?.type ?? "str";
      const portMedia = srcPort?.media ?? null;
      const typeColor = getPortIconColor(portType, portMedia);

      let stroke = typeColor;
      let strokeWidth = 3;
      let strokeOpacity = 0.75;
      let strokeDasharray: string | undefined;
      let animated = false;
      if (runState) {
        if (sourceState?.status === "FAILED") {
          stroke = "var(--color-status-failed)";
          strokeWidth = 3.5;
          strokeOpacity = 0.9;
        } else if (isRunning) {
          strokeWidth = 3.5;
          strokeOpacity = 0.95;
          animated = true;
        } else if (sourceState?.status === "SUCCESS") {
          strokeOpacity = 0.85;
        } else {
          strokeWidth = 2.5;
          strokeOpacity = 0.3;
          if (sourceState?.status === "CANCELED" || sourceState?.status === "BLOCKED") {
            strokeDasharray = "6 4";
          }
        }
      }

      edges.push({
        id: `${ref.from_node}.${ref.output}->${targetId}.${portName}`,
        source: ref.from_node,
        sourceHandle: outputHandleId(ref.output),
        target: targetId,
        targetHandle: inputHandleId(portName),
        animated,
        style: { stroke, strokeWidth, strokeOpacity, strokeDasharray },
        data: {
          portType,
          portMedia,
          typeColor,
          fromNode: ref.from_node,
          output: ref.output,
          toNode: targetId,
          input: portName,
        },
      });
    }
  }

  // React Flow requires parent nodes to appear before child nodes
  return {
    nodes: [...stageNodes, ...childNodes],
    edges,
    absolutePositions,
    stageGroupPositions,
  };
}

export function findStageAtPosition(
  flowPos: { x: number; y: number },
  stageNodes: ReadonlyArray<StageGroupGraphNode>,
): string | undefined {
  for (const stageNode of stageNodes) {
    const x = stageNode.position.x;
    const y = stageNode.position.y;
    const width =
      typeof stageNode.style?.width === "number" ? stageNode.style.width : 0;
    const height =
      typeof stageNode.style?.height === "number" ? stageNode.style.height : 0;
    if (
      flowPos.x >= x &&
      flowPos.x <= x + width &&
      flowPos.y >= y &&
      flowPos.y <= y + height
    ) {
      return stageNode.data.stageId;
    }
  }
  return undefined;
}

export function findClosestStage(
  flowPos: { x: number; y: number },
  stageNodes: ReadonlyArray<StageGroupGraphNode>,
  defaultStageId: string = DEFAULT_STAGE_ID,
): string {
  if (stageNodes.length === 0) return defaultStageId;
  let closestStageId = stageNodes[0].data.stageId;
  let minDistanceSq = Infinity;

  for (const stageNode of stageNodes) {
    const x = stageNode.position.x;
    const y = stageNode.position.y;
    const width =
      typeof stageNode.style?.width === "number" ? stageNode.style.width : 0;
    const height =
      typeof stageNode.style?.height === "number" ? stageNode.style.height : 0;

    // If directly inside, return immediately
    if (
      flowPos.x >= x &&
      flowPos.x <= x + width &&
      flowPos.y >= y &&
      flowPos.y <= y + height
    ) {
      return stageNode.data.stageId;
    }

    // Measure distance from cursor to stage box center
    const centerX = x + width / 2;
    const centerY = y + height / 2;
    const distSq = (flowPos.x - centerX) ** 2 + (flowPos.y - centerY) ** 2;
    if (distSq < minDistanceSq) {
      minDistanceSq = distSq;
      closestStageId = stageNode.data.stageId;
    }
  }

  return closestStageId;
}
