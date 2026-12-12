import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { duplicateRun } from "../api/client";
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
import { StageStatus } from "../stepper/StageCard";
import { StepperView } from "../stepper/StepperView";
import { ControlButton } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";
import { PropertiesBarAside } from "./PropertiesBarAside";
import { RunActionDraftContext, type RunActionDrafts } from "./runActionDrafts";
import { getRunStages, stageOfNode } from "./runStages";
import { StageActivity } from "./StageActivity";
import { StageRunContent } from "./StageRunContent";
import { RunReset } from "./RunReset";
import { LogsPanel } from "./LogsPanel";

export type RunViewMode = "stepper" | "graph";

export interface RunInspectorProps {
  header?: ReactNode;
  onRunUpdated?: (run: RunState) => void;
  onRunDuplicated?: (childId: string) => void;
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
export function RunInspector(props: RunInspectorProps) {
  return <RunActionDraftProvider key={props.runState.id}><RunInspection {...props} /></RunActionDraftProvider>;
}

function RunActionDraftProvider({ children }: { children: ReactNode }) {
  const [drafts, setDrafts] = useState<RunActionDrafts>({});
  return <RunActionDraftContext.Provider value={{ drafts, setDrafts }}>{children}</RunActionDraftContext.Provider>;
}

function RunInspection({
  header,
  onRunUpdated,
  onRunDuplicated,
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

  const [selectedStageId, setSelectedStageId] = useState<string>();
  const [logsRevision, setLogsRevision] = useState(0);
  const [duplicating, setDuplicating] = useState(false);
  const [duplicateError, setDuplicateError] = useState("");
  const canDuplicate = onRunDuplicated && runState.status === "WAITING_FOR_USER" &&
    !runState.cancel_requested && !Object.values(runState.nodes).some(
      node => node.status === "RUNNING" || node.status === "BUILDING_ENVIRONMENT",
    );
  const logsNodeId = logsRevision ? selectedNodeId : undefined;
  const snapshotWorkflow = runState.workflow_snapshot ?? editorWorkflow ?? { version: 1 };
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
    const recorded = runState.recorded_ports?.find(
      (p) =>
        p.node_id === nodeId &&
        p.direction === "output" &&
        p.port === output.name &&
        p.status === "produced",
    );
    onPreviewArtifact(
      buildOutputPreviewTarget(runState.id, nodeId, output, recorded),
    );
  };

  const handleLayoutModeChange = (mode: RunLayoutMode) => {
    if (onChangeRunLayoutMode) {
      onChangeRunLayoutMode(mode);
    } else {
      setInternalLayoutMode(mode);
    }
  };

  const stages = getRunStages(snapshotWorkflow, runState);
  const activeStage = stages.find(stage => stage.actions.length) ??
    stages.find(stage => stage.failedNode) ?? stages.find(stage => stage.running) ?? stages.at(-1);
  const stage = stages.find(stage => stage.id === (
    selectedNodeId ? stageOfNode(snapshotWorkflow, selectedNodeId) : selectedStageId
  )) ?? activeStage;

  function selectStage(stageId: string | undefined) {
    setSelectedStageId(stageId);
    onSelectNode(undefined);
    setLogsRevision(0);
  }

  function selectOperation(nodeId: string | undefined) {
    onSelectNode(nodeId);
    setLogsRevision(previous => nodeId ? previous + 1 : 0);
  }

  function closeLogs() {
    setLogsRevision(0);
  }

  async function handleDuplicate() {
    if (!onRunDuplicated || duplicating) return;
    setDuplicating(true);
    setDuplicateError("");
    try {
      const child = await duplicateRun(runState.id);
      onRunDuplicated(child.run_id);
    } catch (err) {
      setDuplicateError(err instanceof Error ? err.message : String(err));
    } finally {
      setDuplicating(false);
    }
  }

  const stagePicker = stage && (
    <label className="flex flex-col gap-1 text-xs font-semibold">
      Stage
      <select aria-label="Stage" value={stage.id} className="w-full px-2 py-1"
        onChange={event => selectStage(event.target.value)}>
        {stages.map(item => (
          <option key={item.id} value={item.id}>
            {item.title}{item.actions.length ? ` · ${item.actions.length} waiting` : ""}
          </option>
        ))}
      </select>
    </label>
  );
  const failedNodeId = stage?.failedNode?.id;
  const stagePanel = stage && (
    <div key={stage.id} className="space-y-3 px-1 pb-3">
      {stagePicker}
      <StageStatus stage={stage} />
      <StageRunContent run={runState} stage={stage} onApproved={onApproved}
        onCheckpointAnswered={onCheckpointAnswered} onPreviewArtifact={onPreviewArtifact} />
      <StageActivity collapsibleHistory run={runState} stage={stage} onSelectNode={selectOperation} />
      {failedNodeId && (
        <button type="button" className="control-button" onClick={() => selectOperation(failedNodeId)}>View failure logs</button>
      )}
    </div>
  );

  return (
    <div className="flex flex-1 min-h-0 flex-row overflow-hidden">
      {/* Center Workspace + Bottom Docked Logs Drawer */}
      <div
        className="flex flex-1 min-w-[360px] flex-col overflow-hidden relative"
        style={{ backgroundColor: "var(--bg-canvas)" }}
      >
        {header}
        {(canDuplicate || duplicateError || runState.parent_run_id) && (
          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-[var(--border-subtle)] px-3 py-2 text-xs">
            {canDuplicate && <ControlButton icon="copy" text={duplicating ? "Duplicating…" : "Duplicate run"}
              disabled={duplicating} onClick={() => void handleDuplicate()} />}
            {runState.parent_run_id && <span>Duplicated from <code>{runState.parent_run_id}</code></span>}
            {duplicateError && <p role="alert">{duplicateError}</p>}
          </div>
        )}
        {onRunUpdated && <RunReset key={runState.decisions.filter(d => d.kind === "node_reset").at(-1)?.occurrence_id} run={runState} onRunUpdated={onRunUpdated} />}
        {/* Visually present view mode title for accessibility and tests */}
        <h2 className="sr-only">
          {viewMode === "stepper"
            ? "Workflow Stages (Stepper)"
            : "Workflow DAG (Graph)"}
        </h2>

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
              stages={stages}
              runDiff={computedDiff}
              selectedNodeId={selectedNodeId}
              workflowDoc={{ workflow: snapshotWorkflow }}
              onSelectNode={selectOperation}
              onPreviewArtifact={onPreviewArtifact}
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
              onSelectNode={selectOperation}
              selectedStageId={selectedNodeId ? undefined : stage?.id}
              onSelectStage={selectStage}
              onSelectValidator={(_sid, valNodeId) => selectOperation(valNodeId)}
              onPreviewOutput={handlePreviewNodeOutput}
              readOnly={true}
              fitViewTrigger={fitTrigger}
              heightClassName="h-full"
            />
          )}
        </div>

        {logsNodeId && (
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
                  Selected Node: <strong>{logsNodeId}</strong> (
                  {runState.nodes[logsNodeId]?.status ?? "PENDING"})
                </span>
              </div>
            )}
            <LogsPanel key={`${logsNodeId}-${logsRevision}`}
              initialTab={runState.nodes[logsNodeId]?.status === "FAILED" ? "stderr" : "stdout"}
              runId={runState.id}
              nodeId={logsNodeId}
              onClose={closeLogs}
            />
          </div>
        )}
      </div>

      {viewMode === "graph" && stage && !selectedNodeId ? (
        <PropertiesBarAside aria-label="Stage properties">
          <div className="PropertiesHeader">{stage.title}</div>
          <div className="PropertiesBoxRoot">
            {stagePanel}
            {stage.nodes.length + Number(Boolean(stage.validator)) > 0 && (
              <details className="px-1 text-xs">
                <summary className="cursor-pointer font-semibold">Technical details</summary>
                <ul className="mt-2 space-y-1">
                  {[...stage.nodes, ...(stage.validator ? [stage.validator] : [])].map(node => (
                    <li key={node.id}>
                      <button type="button" className="control-button" onClick={() => selectOperation(node.id)}>
                        {node.spec?.title || node.id}
                      </button>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        </PropertiesBarAside>
      ) : viewMode === "graph" && selectedNodeId && (
        <NodeInspector
          nodeId={selectedNodeId}
          workflow={snapshotWorkflow}
          opsMap={opsMap}
          runState={runState}
          nodeDiff={computedDiff?.nodes?.[selectedNodeId]}
          readOnly={true}
          onPreviewArtifact={onPreviewArtifact}
          runStagePanel={viewMode === "graph" ? stagePanel : undefined}
        />
      )}
    </div>
  );
}
