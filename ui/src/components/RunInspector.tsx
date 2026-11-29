import { useEffect, useMemo, useRef, useState } from "react";
import type {
  OpEntry,
  OutputPortSpec,
  RunState,
  Workflow,
  WorkflowLayout,
} from "../api/types.gen";
import { GraphView } from "../graph/GraphView";
import type { RunLayoutMode } from "../graph/layout";
import {
  buildOutputPreviewTarget,
  NodeInspector,
  type ArtifactPreviewTarget,
} from "../graph/NodeInspector";
import { computeWorkflowRunDiff, type WorkflowRunDiff } from "../graph/runDiff";
import { CheckpointCard } from "../stepper/CheckpointCard";
import { StageApprovalCard } from "../stepper/StageApprovalCard";
import { StepperView } from "../stepper/StepperView";
import { FeatherIcon } from "./FeatherIcon";
import { StageRepairHistory } from "./StageRepairHistory";
import { LogsPanel } from "./LogsPanel";

export type RunViewMode = "stepper" | "graph";

export interface RunInspectorProps {
  runState: RunState;
  viewMode: RunViewMode;
  ops: ReadonlyArray<OpEntry>;
  opsMap: Record<string, OpEntry>;
  /** Current live editor workflow (optional, used only for computing diff vs run snapshot). */
  editorWorkflow?: Workflow | null;
  /** Fallback layout if the run has no layout_snapshot. */
  fallbackLayout?: WorkflowLayout | null;
  /** Precomputed run diff (if omitted, computed from editorWorkflow vs runState). */
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  onSelectNode: (nodeId: string | undefined) => void;
  onPreviewArtifact: (target: ArtifactPreviewTarget) => void;
  onApproved?: (stageId: string) => void;
  onCheckpointAnswered?: () => void;
  /** Optional header strip above LogsPanel showing selected node id + status. */
  showLogsHeader?: boolean;
  /** Render the right-side NodeInspector inside RunInspector (default true). */
  showNodeInspector?: boolean;
  /** Optional controlled run DAG layout mode (when hosted in an external toolbar). */
  runLayoutMode?: RunLayoutMode;
  onChangeRunLayoutMode?: (mode: RunLayoutMode) => void;
  /** Render the inline Graph layout toggle inside RunInspector (default true). */
  showLayoutToggle?: boolean;
}

/**
 * Unified read-only run snapshot inspector shared between `/runs/:id` (RunDetail)
 * and in-editor Run Inspection mode (WorkflowEditor).
 *
 * Always renders the run's true `workflow_snapshot` and `layout_snapshot` (falling back
 * to `editorWorkflow` / `fallbackLayout` only when a legacy run lacks snapshots).
 */
export function RunInspector({
  runState,
  viewMode,
  ops,
  opsMap,
  editorWorkflow = null,
  fallbackLayout = null,
  runDiff: externalRunDiff,
  selectedNodeId,
  onSelectNode,
  onPreviewArtifact,
  onApproved,
  onCheckpointAnswered,
  showLogsHeader = false,
  showNodeInspector = true,
  runLayoutMode: controlledLayoutMode,
  onChangeRunLayoutMode,
  showLayoutToggle = true,
}: RunInspectorProps) {
  const [internalLayoutMode, setInternalLayoutMode] =
    useState<RunLayoutMode>("relayout");
  const runLayoutMode = controlledLayoutMode ?? internalLayoutMode;
  const [fitTrigger, setFitTrigger] = useState<number>(0);
  const prevLayoutModeRef = useRef<RunLayoutMode>(runLayoutMode);

  useEffect(() => {
    if (prevLayoutModeRef.current !== runLayoutMode) {
      prevLayoutModeRef.current = runLayoutMode;
      setFitTrigger((c) => c + 1);
    }
  }, [runLayoutMode]);

  const snapshotWorkflow = runState.workflow_snapshot ?? editorWorkflow ?? null;
  const snapshotLayout = runState.layout_snapshot ?? fallbackLayout ?? null;

  const computedDiff = useMemo(
    () =>
      externalRunDiff !== undefined
        ? externalRunDiff
        : editorWorkflow
          ? computeWorkflowRunDiff(editorWorkflow, runState)
          : null,
    [externalRunDiff, editorWorkflow, runState],
  );

  const handlePreviewNodeOutput = (nodeId: string, output: OutputPortSpec) => {
    onPreviewArtifact(buildOutputPreviewTarget(runState.id, nodeId, output));
  };

  const handleLayoutModeChange = (mode: RunLayoutMode) => {
    if (onChangeRunLayoutMode) {
      onChangeRunLayoutMode(mode);
    } else {
      setInternalLayoutMode(mode);
    }
  };

  const openCheckpoints = runState.checkpoints.filter((cp) => !cp.answered_at);
  const waitingGates = Object.values(runState.stage_gates).filter(
    (g) => g.status === "WAITING" && !runState.cancel_requested &&
      (runState.status === "RUNNING" || runState.status === "WAITING_FOR_USER"),
  );

  return (
    <div className="flex flex-1 min-h-0 flex-row overflow-hidden">
      {/* Center Workspace + Bottom Docked Logs Drawer */}
      <div
        className="flex flex-1 min-w-0 flex-col overflow-hidden relative"
        style={{ backgroundColor: "var(--bg-canvas)" }}
      >
        {/* Visually present view mode title for accessibility and tests */}
        <h2 className="sr-only">
          {viewMode === "stepper"
            ? "Workflow Stages (Stepper)"
            : "Workflow DAG (Graph)"}
        </h2>

        {/* Open Checkpoints & Stage Approvals overlay in Graph view */}
        {viewMode === "graph" &&
          (waitingGates.length > 0 || openCheckpoints.length > 0) && (
            <div className="p-2.5 space-y-2 shrink-0 max-h-[40vh] overflow-y-auto">
              {waitingGates.map((gate) => (
                <StageApprovalCard
                  key={gate.occurrence_id}
                  runId={runState.id}
                  stageId={gate.stage_id}
                  stageTitle={
                    snapshotWorkflow?.stages?.[gate.stage_id]?.title ||
                    gate.stage_id
                  }
                  gateState={gate}
                  runInputs={runState.run_inputs}
                  onApproved={onApproved}
                />
              ))}
              {openCheckpoints.map((cp) => (
                <CheckpointCard
                  key={cp.occurrence_id ?? `${cp.node_id}-${cp.checkpoint_id}`}
                  runId={runState.id}
                  checkpoint={cp}
                  onAnswered={() => onCheckpointAnswered?.()}
                />
              ))}
            </div>
          )}

        {/* Client-side layout toggle in standalone Graph view */}
        {showLayoutToggle && viewMode === "graph" && snapshotWorkflow && (
          <div
            data-testid="run-layout-mode-toggle"
            className="absolute top-2.5 right-2.5 z-20 flex items-center rounded shadow-md overflow-hidden text-[11px]"
            style={{
              backgroundColor: "var(--bg-panel)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <button
              type="button"
              data-testid="layout-mode-original"
              aria-pressed={runLayoutMode === "original"}
              onClick={() => handleLayoutModeChange("original")}
              className={`px-2.5 py-1 flex items-center gap-1 transition-colors ${
                runLayoutMode === "original"
                  ? "bg-[var(--color-primary)] text-white font-semibold"
                  : "hover:bg-white/5 text-[var(--text-secondary)]"
              }`}
              title="Original layout: lock baseline nodes to layout.snapshot.json and auto-place added nodes between upstream and downstream"
            >
              <FeatherIcon name="anchor" size={11} />
              <span>Original</span>
            </button>
            <button
              type="button"
              data-testid="layout-mode-relayout"
              aria-pressed={runLayoutMode === "relayout"}
              onClick={() => handleLayoutModeChange("relayout")}
              className={`px-2.5 py-1 flex items-center gap-1 transition-colors ${
                runLayoutMode === "relayout"
                  ? "bg-[var(--color-primary)] text-white font-semibold"
                  : "hover:bg-white/5 text-[var(--text-secondary)]"
              }`}
              title="Re-layout full run DAG with client-side Dagre auto-layout"
            >
              <FeatherIcon name="shuffle" size={11} />
              <span>Re-Layout</span>
            </button>
          </div>
        )}

        <div
          className={`flex-1 min-h-0 ${
            viewMode === "graph" ? "overflow-hidden h-full" : "overflow-y-auto"
          }`}
        >
          {viewMode === "stepper" ? (
            <StepperView
              runState={runState}
              workflowDoc={
                snapshotWorkflow
                  ? { workflow: snapshotWorkflow, layout: snapshotLayout }
                  : null
              }
              runDiff={computedDiff}
              selectedNodeId={selectedNodeId}
              onSelectNode={onSelectNode}
              opsMap={opsMap}
              onApproved={onApproved}
              onCheckpointAnswered={onCheckpointAnswered}
            />
          ) : (
            <GraphView
              workflow={snapshotWorkflow}
              layout={snapshotLayout}
              runLayoutMode={runLayoutMode}
              runState={runState}
              runDiff={computedDiff}
              ops={ops}
              selectedNodeId={selectedNodeId}
              onSelectNode={onSelectNode}
              onSelectValidator={(_sid, valNodeId) => onSelectNode(valNodeId)}
              onPreviewOutput={handlePreviewNodeOutput}
              readOnly={true}
              fitViewTrigger={fitTrigger}
              heightClassName="h-full"
            />
          )}
        </div>

        {viewMode === "graph" && (
          <div className="max-h-[25vh] overflow-y-auto">
            {Object.keys(snapshotWorkflow?.stages ?? {}).map(sid =>
              <StageRepairHistory key={sid} stageId={sid} decisions={runState.decisions} />
            )}
          </div>
        )}

        {/* Bottom Docked Logs Drawer when a node is selected */}
        {selectedNodeId && (
          <div>
            {showLogsHeader && (
              <div
                className="flex items-center justify-between px-3 py-1 text-xs"
                style={{
                  backgroundColor: "var(--bg-panel)",
                  borderTop: "1px solid var(--border-subtle)",
                }}
              >
                <span className="font-mono">
                  Selected Node: <strong>{selectedNodeId}</strong> (
                  {runState.nodes[selectedNodeId]?.status ?? "PENDING"})
                </span>
              </div>
            )}
            <LogsPanel
              runId={runState.id}
              nodeId={selectedNodeId}
              onClose={() => onSelectNode(undefined)}
            />
          </div>
        )}
      </div>

      {/* Right Docked PropertiesBar */}
      {showNodeInspector && snapshotWorkflow && (
        <NodeInspector
          nodeId={selectedNodeId}
          workflow={snapshotWorkflow}
          opsMap={opsMap}
          runState={runState}
          nodeDiff={
            selectedNodeId ? computedDiff?.nodes?.[selectedNodeId] : undefined
          }
          readOnly={true}
          onPreviewArtifact={onPreviewArtifact}
          onCheckpointAnswered={onCheckpointAnswered}
        />
      )}
    </div>
  );
}
