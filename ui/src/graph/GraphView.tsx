import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type KeyboardEvent } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Connection,
  type Edge,
  type NodeTypes,
  type OnConnectStartParams,
  type OnEdgesChange,
  type OnMoveEnd,
  type OnNodesChange,
} from "@xyflow/react";
import type {
  OpEntry,
  OutputPortSpec,
  RunState,
  Workflow,
  WorkflowDocument,
  WorkflowLayout,
} from "../api/types.gen";
import {
  buildGraphElements,
  DEFAULT_STAGE_ID,
  findClosestStage,
  findStageAtPosition,
  type RunLayoutMode,
} from "./layout";
import { OP_DRAG_MIME } from "./OpPalette";
import type { WorkflowRunDiff } from "./runDiff";
import { StageGroupNode } from "./StageGroupNode";
import {
  extractStageId,
  isStageGroupId,
  isStageValidatorNodeId,
  type GraphNode,
  type StageGroupGraphNode,
} from "./types";
import { useTheme } from "../theme";
import { ProgressClock } from "../components/OperationProgress";
import { ActionMenu, prefersNativeContextMenu, type MenuAction, type MenuAnchor } from "../components/ActionMenu";
import { GraphMenuButton, GraphMenuContext, type GraphMenuPlacement, type GraphMenuTarget } from "./GraphMenuTarget";
import { WorkflowNode } from "./WorkflowNode";

const NODE_TYPES: NodeTypes = {
  stageGroup: StageGroupNode,
  workflowNode: WorkflowNode,
};

export interface WireDropOnPaneEvent {
  originNodeId: string;
  originHandleId: string;
  handleType: "source" | "target";
  screenPos: { x: number; y: number };
  flowPos: { x: number; y: number };
  stageId: string;
}

export interface GraphViewProps {
  workflowDoc?: WorkflowDocument | null;
  workflow?: Workflow | null;
  layout?: WorkflowLayout | null;
  runLayoutMode?: RunLayoutMode;
  runState?: RunState | null;
  runDiff?: WorkflowRunDiff | null;
  ops?: ReadonlyArray<OpEntry>;
  selectedNodeId?: string;
  onSelectNode?: (nodeId: string | undefined) => void;
  selectedEdgeId?: string;
  onSelectEdge?: (edgeId: string | undefined) => void;
  selectedStageId?: string;
  onSelectStage?: (stageId: string | undefined) => void;
  onSelectValidator?: (stageId: string, validatorNodeId: string) => void;
  onDeleteStage?: (stageId: string) => void;
  readOnly?: boolean;
  onNodesChange?: OnNodesChange<GraphNode>;
  onEdgesChange?: OnEdgesChange<Edge>;
  onConnect?: (connection: Connection) => void;
  onNodeDragStop?: (nodeId: string, absX: number, absY: number) => void;
  onStageDragStop?: (stageId: string, dx: number, dy: number) => void;
  onDropOp?: (
    opId: string,
    position: { x: number; y: number },
    stageId?: string,
  ) => void;
  getMenuActions?: (
    target: GraphMenuTarget, placement: GraphMenuPlacement, focusNode: (nodeId: string) => void,
  ) => MenuAction[];
  onWireDropOnPane?: (event: WireDropOnPaneEvent) => void;
  onViewportChange?: (viewport: { x: number; y: number; zoom: number }) => void;
  onLiteralChange?: (nodeId: string, portName: string, value: unknown) => void;
  onPreviewOutput?: (nodeId: string, output: OutputPortSpec) => void;
  onMeasuredDimensionsChange?: (
    dims: Record<string, { width: number; height: number }>,
  ) => void;
  hasSavedViewport?: boolean;
  fitViewTrigger?: number;
  heightClassName?: string;
}

function synthesizeWorkflowFromRun(runState: RunState): Workflow {
  const nodes: Workflow["nodes"] = {};
  for (const nodeId of Object.keys(runState.nodes)) {
    if (isStageValidatorNodeId(nodeId)) {
      continue;
    }
    nodes[nodeId] = {
      op: "unknown",
      stage: "main",
      inputs: {},
    };
  }
  return {
    version: 1,
    name: runState.workflow_path,
    stages: { main: { title: "Workflow", require_approval: false } },
    nodes,
  };
}

function GraphCanvasInner({
  workflowDoc,
  workflow: workflowProp,
  layout: layoutProp,
  runLayoutMode = "original",
  runState,
  runDiff = null,
  ops = [],
  selectedNodeId,
  onSelectNode,
  selectedEdgeId,
  onSelectEdge,
  selectedStageId,
  onSelectStage,
  onSelectValidator,
  onDeleteStage,
  readOnly = true,
  onNodesChange: externalOnNodesChange,
  onEdgesChange,
  onConnect,
  onNodeDragStop,
  onStageDragStop,
  onDropOp,
  onWireDropOnPane,
  getMenuActions,
  onViewportChange,
  onLiteralChange,
  onPreviewOutput,
  onMeasuredDimensionsChange,
  fitViewTrigger = 0,
  heightClassName = "h-full",
}: GraphViewProps) {
  const { resolvedTheme } = useTheme();
  const reactFlow = useReactFlow<GraphNode, Edge>();
  const containerRef = useRef<HTMLDivElement>(null);
  const [menu, setMenu] = useState<{
    anchor: MenuAnchor; target: GraphMenuTarget; placement: GraphMenuPlacement; label: string;
  } | null>(null);
  const menusEnabled = Boolean(getMenuActions);
  const dismissedOnPane = useRef<PointerEvent | null>(null);
  const connectingRef = useRef<OnConnectStartParams | null>(null);
  const didConnectRef = useRef<boolean>(false);

  const effectiveWorkflow = useMemo<Workflow | null>(() => {
    if (workflowProp) return workflowProp;
    if (workflowDoc?.workflow) return workflowDoc.workflow;
    if (runState) return synthesizeWorkflowFromRun(runState);
    return null;
  }, [workflowProp, workflowDoc, runState]);

  const effectiveLayout = layoutProp ?? workflowDoc?.layout ?? null;

  const opsMap = useMemo<Record<string, OpEntry>>(() => {
    const map: Record<string, OpEntry> = {};
    for (const entry of ops) {
      map[entry.id] = entry;
    }
    return map;
  }, [ops]);

  const measuredDimsRef = useRef<
    Record<string, { width: number; height: number }>
  >({});
  const [measuredDims, setMeasuredDims] = useState<
    Record<string, { width: number; height: number }>
  >({});

  const built = useMemo(() => {
    if (!effectiveWorkflow) {
      return {
        nodes: [] as Array<GraphNode>,
        edges: [] as Array<Edge>,
        stageGroupPositions: {} as Record<string, { x: number; y: number }>,
      };
    }
    return buildGraphElements(effectiveWorkflow, {
      layout: effectiveLayout,
      runLayoutMode,
      opsMap,
      runState,
      runDiff,
      selectedNodeId,
      selectedStageId,
      onSelectStage,
      onSelectValidator,
      onDeleteStage,
      readOnly,
      onLiteralChange,
      onPreviewOutput,
      measuredDimensions: measuredDims,
    });
  }, [
    effectiveWorkflow,
    effectiveLayout,
    runLayoutMode,
    opsMap,
    runState,
    runDiff,
    selectedNodeId,
    selectedStageId,
    onSelectStage,
    onSelectValidator,
    onDeleteStage,
    readOnly,
    onLiteralChange,
    onPreviewOutput,
    measuredDims,
  ]);

  const [hoveredStageId, setHoveredStageId] = useState<string | undefined>(
    undefined,
  );

  const stageNodes = useMemo(() => {
    return built.nodes.filter((n): n is StageGroupGraphNode =>
      isStageGroupId(n.id),
    );
  }, [built.nodes]);

  const [rfNodes, setRfNodes] = useState<Array<GraphNode>>(built.nodes);

  useEffect(() => {
    if (!hoveredStageId) {
      setRfNodes(built.nodes);
    } else {
      setRfNodes(
        built.nodes.map((node): GraphNode => {
          if (node.type === "stageGroup") {
            const sid = extractStageId(node.id);
            const isTarget = sid === hoveredStageId;
            return {
              ...node,
              data: {
                ...node.data,
                isDropTarget: isTarget,
              },
            };
          }
          return node;
        }),
      );
    }
  }, [built.nodes, hoveredStageId]);

  useEffect(() => {
    if (fitViewTrigger > 0) {
      requestAnimationFrame(() => {
        void reactFlow.fitView({ padding: 0.2, minZoom: 0.125 });
      });
    }
  }, [fitViewTrigger, reactFlow]);

  const initialFitDoneRef = useRef(false);
  useEffect(() => {
    if (!initialFitDoneRef.current && rfNodes.length > 0) {
      initialFitDoneRef.current = true;
      requestAnimationFrame(() => {
        void reactFlow.fitView({ padding: 0.2, minZoom: 0.125 });
      });
    }
  }, [rfNodes.length, reactFlow]);

  const renderedEdges = useMemo(() => {
    if (selectedEdgeId) {
      return built.edges.map((edge) =>
        edge.id === selectedEdgeId
          ? {
              ...edge,
              selected: true,
              zIndex: 20,
              className: "is-selected-edge",
              style: { ...edge.style, stroke: "var(--color-primary)", strokeWidth: 5, strokeOpacity: 1 },
            }
          : {
              ...edge,
              className: "is-dimmed-edge",
              style: { ...edge.style, strokeOpacity: 0.22 },
            },
      );
    }

    if (selectedNodeId && !isStageGroupId(selectedNodeId) && !isStageValidatorNodeId(selectedNodeId)) {
      return built.edges.map((edge) =>
        edge.source === selectedNodeId || edge.target === selectedNodeId
          ? {
              ...edge,
              zIndex: 15,
              className: "is-connected-edge",
              style: { ...edge.style, strokeWidth: 4.5, strokeOpacity: 1 },
            }
          : {
              ...edge,
              className: "is-dimmed-edge",
              style: { ...edge.style, strokeWidth: 2, strokeOpacity: 0.18 },
            },
      );
    }

    return built.edges;
  }, [built.edges, selectedEdgeId, selectedNodeId]);

  const handleNodesChange: OnNodesChange<GraphNode> = useCallback(
    (changes) => {
      let dimsChanged = false;
      const nextDims = { ...measuredDimsRef.current };
      for (const change of changes) {
        if (
          change.type === "dimensions" &&
          change.dimensions &&
          change.dimensions.width > 0 &&
          change.dimensions.height > 0
        ) {
          const prev = nextDims[change.id];
          if (
            !prev ||
            Math.abs(prev.width - change.dimensions.width) > 1 ||
            Math.abs(prev.height - change.dimensions.height) > 1
          ) {
            nextDims[change.id] = change.dimensions;
            dimsChanged = true;
          }
        }
      }
      if (dimsChanged) {
        measuredDimsRef.current = nextDims;
        setMeasuredDims(nextDims);
        onMeasuredDimensionsChange?.(nextDims);
      }

      if (!readOnly) {
        setRfNodes((prev) => changes.applyTo(prev));
      }
      externalOnNodesChange?.(changes);
    },
    [readOnly, externalOnNodesChange, onMeasuredDimensionsChange],
  );

  const handleMoveEnd: OnMoveEnd | undefined = onViewportChange
    ? (event, viewport) => {
        if (!event) return;
        onViewportChange({
          x: Math.round(viewport.x * 100) / 100,
          y: Math.round(viewport.y * 100) / 100,
          zoom: Math.round(viewport.zoom * 1000) / 1000,
        });
      }
    : undefined;

  function openMenu(event: MouseEvent | KeyboardEvent, atPointer: boolean) {
    if (!menusEnabled || !(event.target instanceof Element)) return;
    const element = event.target;
    if (element.closest("a") || prefersNativeContextMenu(event)) return;

    const button = element.closest<HTMLButtonElement>("[data-graph-menu-trigger]");
    const node = element.closest<HTMLElement>("[data-graph-menu-node]") ??
      (element.classList.contains("react-flow__node") ? element.querySelector<HTMLElement>("[data-graph-menu-node]") : null);
    const stage = element.closest<HTMLElement>("[data-graph-menu-stage]");
    const output = element.closest<HTMLElement>("[data-graph-menu-output]");
    const edgeElement = element.closest<SVGElement>(".react-flow__edge");
    const edgeId = edgeElement?.getAttribute("data-id") ??
      element.closest<HTMLElement>("[data-graph-menu-edge]")?.dataset.graphMenuEdge;
    const edge = renderedEdges.find((candidate) => candidate.id === edgeId);
    let target: GraphMenuTarget;
    let label: string;
    let focusTarget: HTMLElement | SVGElement | null | undefined;
    if (readOnly) {
      if (!node || !runState || !Object.hasOwn(runState.nodes, node.dataset.graphMenuNode!)) return;
      target = { kind: "node", nodeId: node.dataset.graphMenuNode! };
      label = `Operation ${target.nodeId}`;
      focusTarget = node.querySelector<HTMLButtonElement>("button[data-graph-menu-trigger]");
    } else if (edge) {
      target = { kind: "edge", edge };
      label = `Connection from ${edge.source} to ${edge.target}`;
      focusTarget = edgeElement;
    } else if (node && output) {
      target = { kind: "output", nodeId: node.dataset.graphMenuNode!, port: output.dataset.graphMenuOutput! };
      label = `Output ${target.nodeId}.${target.port}`;
      focusTarget = output.querySelector<HTMLButtonElement>("button[data-graph-menu-trigger]");
    } else if (node) {
      target = { kind: "node", nodeId: node.dataset.graphMenuNode! };
      label = `Operation ${target.nodeId}`;
      focusTarget = node.querySelector<HTMLButtonElement>("button[data-graph-menu-trigger]");
    } else if (stage) {
      target = { kind: "stage", stageId: stage.dataset.graphMenuStage! };
      label = `Stage ${target.stageId}`;
      focusTarget = stage.closest(".react-flow__node")?.querySelector<HTMLButtonElement>("button[data-graph-menu-trigger]");
    } else if (button || element.classList.contains("react-flow__pane")) {
      target = { kind: "canvas" };
      label = "Canvas actions";
    } else {
      return;
    }

    const canvasButton = containerRef.current?.querySelector<HTMLButtonElement>("[data-canvas-menu] button");
    const trigger = button ?? focusTarget ?? canvasButton;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const screenPos = atPointer && "clientX" in event
      ? { x: event.clientX, y: event.clientY }
      : { x: rect.left, y: rect.bottom };
    const nodeRight = target.kind === "output" ? node?.getBoundingClientRect().right : undefined;
    const flowPos = reactFlow.screenToFlowPosition(nodeRight === undefined ? screenPos : {
      x: nodeRight + 24 * reactFlow.getViewport().zoom,
      y: screenPos.y,
    });
    const stageId = findStageAtPosition(flowPos, stageNodes) ??
      findClosestStage(flowPos, stageNodes, DEFAULT_STAGE_ID);
    event.preventDefault();
    event.stopPropagation();
    setMenu({ anchor: { ...screenPos, trigger }, target, label, placement: { screenPos, flowPos, stageId } });
  }

  const menuActions = menu && menusEnabled && getMenuActions?.(
    menu.target, menu.placement, (nodeId) => {
      onSelectEdge?.(undefined);
      onSelectNode?.(nodeId);
      void reactFlow.fitView({ nodes: [{ id: nodeId }], padding: 0.35, maxZoom: 1.2 });
    },
  );

  if (!effectiveWorkflow) {
    return (
      <div
        data-testid="graph-view-empty"
        className={`flex ${heightClassName} items-center justify-center text-sm`}
        style={{
          backgroundColor: "var(--bg-canvas)",
          color: "var(--text-secondary)",
        }}
      >
        No workflow loaded.
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      data-testid="graph-view"
      className={`${heightClassName} relative w-full overflow-hidden`}
      style={{ backgroundColor: "var(--bg-canvas)" }}
      onContextMenuCapture={(event) => openMenu(event, true)}
      onPointerDownCapture={(event) => {
        if (dismissedOnPane.current !== event.nativeEvent) {
          dismissedOnPane.current = null;
        }
      }}
      onClickCapture={(event) => {
        if (event.target instanceof Element && event.target.closest("[data-graph-menu-trigger]")) {
          openMenu(event, false);
        }
      }}
      onKeyDownCapture={(event) => {
        if ((event.key === "F10" && event.shiftKey) || event.key === "ContextMenu") openMenu(event, false);
      }}
      onDragOver={(e) => {
        if (readOnly || !onDropOp) return;
        const types = e.dataTransfer?.types;
        const hasOpMime = types ? Array.from(types).includes(OP_DRAG_MIME) : false;
        if (hasOpMime) {
          e.preventDefault();
          if (e.dataTransfer) {
            e.dataTransfer.dropEffect = "copy";
          }
          let flowPos = reactFlow.screenToFlowPosition({
            x: e.clientX,
            y: e.clientY,
          });
          if (!Number.isFinite(flowPos.x) || !Number.isFinite(flowPos.y)) {
            const vp = reactFlow.getViewport?.() ?? { x: 0, y: 0, zoom: 1 };
            const zoom = Number.isFinite(vp.zoom) && vp.zoom > 0 ? vp.zoom : 1;
            const vpX = Number.isFinite(vp.x) ? vp.x : 0;
            const vpY = Number.isFinite(vp.y) ? vp.y : 0;
            const containerRect = e.currentTarget.getBoundingClientRect();
            const clientX = Number.isFinite(e.clientX) ? e.clientX : 0;
            const clientY = Number.isFinite(e.clientY) ? e.clientY : 0;
            const left = Number.isFinite(containerRect?.left) ? containerRect.left : 0;
            const top = Number.isFinite(containerRect?.top) ? containerRect.top : 0;
            flowPos = {
              x: (clientX - left - vpX) / zoom,
              y: (clientY - top - vpY) / zoom,
            };
          }
          const hit = findStageAtPosition(flowPos, stageNodes);
          if (hit !== hoveredStageId) {
            setHoveredStageId(hit);
          }
        }
      }}
      onDragLeave={(e) => {
        if (
          e.relatedTarget instanceof Node &&
          e.currentTarget.contains(e.relatedTarget)
        ) {
          return;
        }
        setHoveredStageId(undefined);
      }}
      onDrop={(e) => {
        if (readOnly || !onDropOp) return;
        setHoveredStageId(undefined);
        const opId = e.dataTransfer.getData(OP_DRAG_MIME);
        if (!opId) return;
        e.preventDefault();
        let flowPos = reactFlow.screenToFlowPosition({
          x: e.clientX,
          y: e.clientY,
        });
        if (!Number.isFinite(flowPos.x) || !Number.isFinite(flowPos.y)) {
          const vp = reactFlow.getViewport?.() ?? { x: 0, y: 0, zoom: 1 };
          const zoom = Number.isFinite(vp.zoom) && vp.zoom > 0 ? vp.zoom : 1;
          const vpX = Number.isFinite(vp.x) ? vp.x : 0;
          const vpY = Number.isFinite(vp.y) ? vp.y : 0;
          const containerRect = e.currentTarget.getBoundingClientRect();
          const clientX = Number.isFinite(e.clientX) ? e.clientX : 0;
          const clientY = Number.isFinite(e.clientY) ? e.clientY : 0;
          const left = Number.isFinite(containerRect?.left) ? containerRect.left : 0;
          const top = Number.isFinite(containerRect?.top) ? containerRect.top : 0;
          flowPos = {
            x: (clientX - left - vpX) / zoom,
            y: (clientY - top - vpY) / zoom,
          };
        }
        const detectedStageId =
          findStageAtPosition(flowPos, stageNodes) ??
          findClosestStage(flowPos, stageNodes, DEFAULT_STAGE_ID);
        onDropOp(opId, flowPos, detectedStageId);
      }}
    >
      {/* Legacy v1 bottom-left workflow title watermark */}
      <div className="BackgroundLabels">
        <div className="Title">{effectiveWorkflow.name}</div>
        {effectiveWorkflow.description && (
          <div className="Description" title={effectiveWorkflow.description}>
            {effectiveWorkflow.description}
          </div>
        )}
      </div>

      <ReactFlow<GraphNode, Edge>
        forceColorMode={resolvedTheme === "day" ? "light" : "dark"}
        nodes={rfNodes}
        edges={renderedEdges}
        nodeTypes={NODE_TYPES}
        fitView={true}
        fitViewOptions={{ padding: 0.2, minZoom: 0.125 }}
        minZoom={0.125}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        edgesReconnectable={false}
        elementsSelectable={true}
        deleteKeyCode={null}
        onNodesChange={handleNodesChange}
        onEdgesChange={onEdgesChange}
        onConnectStart={(_event, params) => {
          didConnectRef.current = false;
          connectingRef.current = params;
        }}
        onConnect={(connection) => {
          didConnectRef.current = true;
          connectingRef.current = null;
          onConnect?.(connection);
        }}
        onConnectEnd={(event) => {
          if (didConnectRef.current || readOnly || !onWireDropOnPane) {
            connectingRef.current = null;
            return;
          }
          const startParams = connectingRef.current;
          connectingRef.current = null;
          if (!startParams?.nodeId || !startParams?.handleId) {
            return;
          }

          const target = event.target as HTMLElement | null;
          const isPane =
            Boolean(
              target?.classList?.contains("react-flow__pane") ||
                target?.closest(".react-flow__pane"),
            ) &&
            !target?.closest(".react-flow__handle") &&
            !target?.closest(".workflow-node");

          if (!isPane) return;

          const clientX =
            "clientX" in event
              ? event.clientX
              : event.touches?.[0]?.clientX ?? 0;
          const clientY =
            "clientY" in event
              ? event.clientY
              : event.touches?.[0]?.clientY ?? 0;

          let flowPos = reactFlow.screenToFlowPosition({
            x: clientX,
            y: clientY,
          });
          if (!Number.isFinite(flowPos.x) || !Number.isFinite(flowPos.y)) {
            const vp = reactFlow.getViewport?.() ?? { x: 0, y: 0, zoom: 1 };
            const zoom = Number.isFinite(vp.zoom) && vp.zoom > 0 ? vp.zoom : 1;
            const vpX = Number.isFinite(vp.x) ? vp.x : 0;
            const vpY = Number.isFinite(vp.y) ? vp.y : 0;
            const containerRect = containerRef.current?.getBoundingClientRect() ?? {
              left: 0,
              top: 0,
            };
            flowPos = {
              x: (clientX - containerRect.left - vpX) / zoom,
              y: (clientY - containerRect.top - vpY) / zoom,
            };
          }

          const stageId =
            findStageAtPosition(flowPos, stageNodes) ??
            findClosestStage(flowPos, stageNodes, DEFAULT_STAGE_ID);

          onWireDropOnPane({
            originNodeId: startParams.nodeId,
            originHandleId: startParams.handleId,
            handleType:
              startParams.handleType === "target" ? "target" : "source",
            screenPos: { x: clientX, y: clientY },
            flowPos,
            stageId,
          });
        }}
        onNodeClick={(_event, node) => {
          if (!isStageGroupId(node.id)) {
            onSelectEdge?.(undefined);
            onSelectStage?.(undefined);
            onSelectNode?.(node.id);
          } else {
            onSelectNode?.(undefined);
            onSelectEdge?.(undefined);
            onSelectStage?.(extractStageId(node.id));
          }
        }}
        onEdgeClick={(_event, edge) => {
          onSelectNode?.(undefined);
          onSelectStage?.(undefined);
          onSelectEdge?.(edge.id);
        }}
        onPaneClick={() => {
          if (dismissedOnPane.current) {
            dismissedOnPane.current = null;
            return;
          }
          onSelectNode?.(undefined);
          onSelectEdge?.(undefined);
          onSelectStage?.(undefined);
        }}
        onNodeDragStop={(_event, node) => {
          if (isStageGroupId(node.id)) {
            if (!onStageDragStop) return;
            const stageId = extractStageId(node.id);
            const initialPos = built.stageGroupPositions[stageId] ?? { x: 0, y: 0 };
            const dx = Math.round(node.position.x - initialPos.x);
            const dy = Math.round(node.position.y - initialPos.y);
            if (dx !== 0 || dy !== 0) {
              onStageDragStop(stageId, dx, dy);
            }
            return;
          }
          if (!onNodeDragStop) return;
          const stageId = effectiveWorkflow.nodes?.[node.id]?.stage || "main";
          const groupPos = built.stageGroupPositions[stageId] ?? { x: 0, y: 0 };
          onNodeDragStop(
            node.id,
            Math.round(groupPos.x + node.position.x),
            Math.round(groupPos.y + node.position.y),
          );
        }}
        onMoveEnd={handleMoveEnd}
        proOptions={{ hideAttribution: true }}
      >
        <Background
          variant={BackgroundVariant.Cross}
          color="var(--canvas-grid)"
          gap={24}
          size={4}
          lineWidth={1}
        />
        <Controls showInteractive={!readOnly} />
        <MiniMap
          bgColor="var(--bg-app)"
          nodeColor={(node) => {
            if (node.type === "stageGroup") return "var(--bg-panel)";
            const status = (node.data as { nodeState?: { status?: string } })
              ?.nodeState?.status;
            if (status === "SUCCESS") return "var(--color-status-success)";
            if (status === "RUNNING" || status === "BUILDING_ENVIRONMENT")
              return "var(--color-status-running)";
            if (status === "FAILED") return "var(--color-status-failed)";
            if (status === "WAITING_FOR_USER") return "var(--color-status-in-queue)";
            if (status === "CANCELED" || status === "BLOCKED")
              return "var(--color-status-canceled)";
            if (status === "PENDING") return "var(--color-status-pending)";
            return "var(--text-tertiary)";
          }}
          maskColor="color-mix(in srgb, var(--bg-app) 60%, transparent)"
        />
      </ReactFlow>
      {menusEnabled && !readOnly && (
        <div className="graph-menu-controls">
          <span data-canvas-menu><GraphMenuButton label="Canvas actions" /></span>
          {selectedEdgeId && (
            <span data-graph-menu-edge={selectedEdgeId}>
              <GraphMenuButton label="Selected connection actions" />
            </span>
          )}
        </div>
      )}
      {menu && menuActions && menuActions.length > 0 && (
        <ActionMenu
          anchor={menu.anchor}
          label={menu.label}
          actions={menuActions}
          onClose={(outsidePointer) => {
            const target = outsidePointer?.target;
            dismissedOnPane.current = target instanceof Element && target.classList.contains("react-flow__pane")
              ? outsidePointer ?? null : null;
            setMenu(null);
          }}
          fallback={containerRef.current?.querySelector("[data-canvas-menu] button")}
        />
      )}
    </div>
  );
}

export function GraphView(props: GraphViewProps) {
  return (
    <ReactFlowProvider>
      <GraphMenuContext.Provider value={props.getMenuActions ? (props.readOnly ? "run" : "draft") : null}>
        <ProgressClock nodes={props.runState?.nodes}>
          <GraphCanvasInner {...props} />
        </ProgressClock>
      </GraphMenuContext.Provider>
    </ReactFlowProvider>
  );
}
