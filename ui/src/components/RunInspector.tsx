import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type {
  OpEntry,
  OutputPortSpec,
  RunState,
  Workflow,
  WorkflowLayout,
} from "../api/types.gen";
import { clipboardAction, type MenuAction } from "./ActionMenu";
import { canResetRunNode } from "./runEligibility";
import { canOpenArtifactInViewer, canPreviewArtifact } from "../previewers/artifactTypes";
import { MAX_DIRECTORY_ZIP_BYTES } from "../previewers/DirectoryPreviewer";
import { includeRecordedPorts } from "../graph/recordedPorts";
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
import { PropertiesBarAside } from "./PropertiesBarAside";
import { RunActionDraftContext, type RunActionDrafts } from "./runActionDrafts";
import { getRunStages } from "./runStages";
import { StageActivity } from "./StageActivity";
import { StageRunContent } from "./StageRunContent";
import { ResetDraftPreview } from "./OperationReset";
import { previewRunState, RunResetDraftContext, type RunResetDraft } from "./runResetDraft";
import { LogsPanel } from "./LogsPanel";

export type RunViewMode = "stepper" | "graph";

export interface RunInspectorProps {
  header?: ReactNode;
  runState: RunState;
  resetDraft?: RunResetDraft;
  actionBusy?: boolean;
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
  runLayoutMode?: RunLayoutMode;
}

/**
 * Unified read-only run snapshot inspector shared between `/runs/:id` (RunDetail)
 * and in-editor Run Inspection mode (WorkflowEditor).
 *
 * Always renders the run's true `workflow_snapshot` and `layout_snapshot` (falling back
 * to `editorWorkflow` / `fallbackLayout` only when a legacy run lacks snapshots).
 */
export function RunInspector(props: RunInspectorProps) {
  return <RunActionDraftProvider key={props.runState.id}>
    <RunResetDraftContext.Provider value={props.resetDraft}>
      <div className="flex min-h-0 flex-1 flex-col">
        {props.resetDraft && <ResetDraftPreview draft={props.resetDraft} />}
        <RunInspection {...props} />
      </div>
    </RunResetDraftContext.Provider>
  </RunActionDraftProvider>;
}

function RunActionDraftProvider({ children }: { children: ReactNode }) {
  const [drafts, setDrafts] = useState<RunActionDrafts>({});
  return <RunActionDraftContext.Provider value={{ drafts, setDrafts }}>{children}</RunActionDraftContext.Provider>;
}

function RunInspection({
  header,
  runState: savedRun,
  resetDraft,
  actionBusy,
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
  runLayoutMode = "relayout",
}: RunInspectorProps) {
  const preview = resetDraft?.dirty && resetDraft.eligible ? resetDraft : undefined;
  const affected = preview?.affected;
  const plan = preview?.displayPlan;
  const runState = useMemo(() => affected ? previewRunState(savedRun, affected, plan) : savedRun,
    [savedRun, affected, plan]);
  const [fitTrigger, setFitTrigger] = useState<number>(0);
  const prevLayoutModeRef = useRef<RunLayoutMode>(runLayoutMode);

  useEffect(() => {
    if (prevLayoutModeRef.current !== runLayoutMode) {
      prevLayoutModeRef.current = runLayoutMode;
      setFitTrigger((c) => c + 1);
    }
  }, [runLayoutMode]);

  const [selectedEdgeId, setSelectedEdgeId] = useState<string>();
  const [selectedStageId, setSelectedStageId] = useState<string>();
  const [logsRevision, setLogsRevision] = useState(0);
  const logsNodeId = logsRevision && selectedNodeId && !affected?.has(selectedNodeId)
    ? selectedNodeId : undefined;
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
        p.port === output.name,
    );
    onPreviewArtifact(
      buildOutputPreviewTarget(runState.id, nodeId, output, recorded),
    );
  };

  const stages = getRunStages(snapshotWorkflow, runState);
  const [menuError, setMenuError] = useState("");
  function nodeMenuActions(nodeId: string): MenuAction[] {
    if (!Object.hasOwn(runState.nodes, nodeId)) return [];
    const spec = snapshotWorkflow.nodes?.[nodeId] ?? stages.find(stage => stage.validator?.id === nodeId)?.validator?.spec;
    const op = spec?.op;
    const actions: MenuAction[] = [];
    if (resetDraft) {
      actions.push({
        label: "Open reset preview",
        disabled: actionBusy || resetDraft.busy || resetDraft.uploading || !canResetRunNode(runState, nodeId),
        select: () => {
          selectOperation(nodeId);
          if (!resetDraft.roots.includes(nodeId)) resetDraft.toggleRoot(nodeId);
          else resetDraft.refresh();
        },
      });
    }
    actions.push(clipboardAction("Copy node ID", nodeId, setMenuError));
    if (op && op !== "unknown") actions.push(clipboardAction("Copy operation name", op, setMenuError));
    actions.push(clipboardAction("Copy reset preview command", `plynx reset ${runState.id} ${nodeId} --preview --json`, setMenuError));

    const available = (runState.recorded_ports ?? []).filter(record =>
      record.node_id === nodeId && record.direction === "output" && record.status === "produced");
    const ports = { inputs: [], outputs: [...(op ? opsMap[op]?.outputs ?? [] : [])] };
    includeRecordedPorts(ports, available);
    for (const record of available) {
      const output = ports.outputs.find(port => port.name === record.port)!;
      const target = buildOutputPreviewTarget(runState.id, nodeId, output, record);
      if (canPreviewArtifact({ ...target, kind: target.outputKind }).previewable) {
        actions.push({ label: `Preview ${record.port}`, select: () => onPreviewArtifact(target) });
      } else if (canOpenArtifactInViewer(target.mediaType, target.filename)) {
        actions.push({ label: `Preview ${record.port}`, select: () => window.open(`${target.url}/view`, "_blank", "noopener") });
      }
      if (target.outputKind !== "directory" || (target.sizeBytes ?? Infinity) <= MAX_DIRECTORY_ZIP_BYTES) {
        actions.push({
          label: `Download ${record.port}`,
          select: () => {
            const link = document.createElement("a");
            link.href = `${target.url}?download=1`;
            link.download = target.filename ?? record.port;
            link.click();
          },
        });
      }
    }
    return actions;
  }

  const activeStage = stages.find(stage => stage.actions.length) ??
    stages.find(stage => stage.failedNode) ?? stages.find(stage => stage.running) ?? stages.at(-1);
  const stage = stages.find(stage => stage.id === (selectedStageId ?? activeStage?.id)) ?? activeStage;

  function selectStage(stageId: string | undefined) {
    setSelectedEdgeId(undefined);
    setSelectedStageId(stageId);
    onSelectNode(undefined);
    setLogsRevision(0);
  }

  function selectOperation(nodeId: string | undefined) {
    setSelectedEdgeId(undefined);
    setSelectedStageId(undefined);
    onSelectNode(nodeId);
    setLogsRevision(previous => nodeId ? previous + 1 : 0);
  }

  function closeLogs() {
    setLogsRevision(0);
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
      <StageRunContent run={runState} stage={stage} opsMap={opsMap} onApproved={onApproved}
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
        {menuError && <p role="alert" className="px-2 text-xs text-[var(--color-error)]">{menuError}</p>}
        {/* Visually present view mode title for accessibility and tests */}
        <h2 className="sr-only">
          {viewMode === "stepper"
            ? "Workflow Stages (Stepper)"
            : "Workflow DAG (Graph)"}
        </h2>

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
              getNodeMenuActions={nodeMenuActions}
              onPreviewArtifact={onPreviewArtifact}
              opsMap={opsMap}
              onApproved={onApproved}
              onCheckpointAnswered={onCheckpointAnswered}
            />
          ) : (
            <GraphView
              workflow={snapshotWorkflow}
              selectedEdgeId={selectedEdgeId}
              onSelectEdge={setSelectedEdgeId}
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
              getMenuActions={target => target.kind === "node" ? nodeMenuActions(target.nodeId) : []}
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
            <LogsPanel
              key={`${logsNodeId}-${logsRevision}`}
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
          onCheckpointAnswered={onCheckpointAnswered}
        />
      )}
    </div>
  );
}
