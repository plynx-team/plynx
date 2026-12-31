import { useContext, useEffect, useRef, useState } from "react";
import { fetchStageFields, StageFormError } from "../api/client";
import type { OpEntry, RunState, StageFields, Workflow, WorkflowDocument } from "../api/types.gen";
import type { MenuAction } from "../components/ActionMenu";
import { StageInputForm } from "../components/StageInputForm";
import { StageRunContent } from "../components/StageRunContent";
import { ProgressClock } from "../components/OperationProgress";
import { RunResetDraftContext } from "../components/runResetDraft";
import { getRunStages, stageOfNode, type RunStage } from "../components/runStages";
import { NodeInspector, type NodeInspectorProps, type OperationTab, type ArtifactPreviewTarget } from "../graph/NodeInspector";
import type { WorkflowRunDiff } from "../graph/runDiff";
import { StageCard } from "./StageCard";

export interface StepperViewProps {
  runState?: RunState | null;
  workflowPath?: string;
  workflowDoc?: WorkflowDocument | null;
  stages?: RunStage[];
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  getNodeMenuActions?: (nodeId: string) => MenuAction[];
  onSelectNode?: (nodeId: string | undefined) => void;
  editControls?: Pick<NodeInspectorProps, "onUpdateNodeSpec" | "onBindReference" | "onUnbindInput" | "onAddStage" | "onToggleStagePort" | "onUpdateStageFieldLabel">;
  opsMap?: Record<string, OpEntry>;
  onApproved?: (stageId: string) => void;
  onCheckpointAnswered?: () => void;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
}

interface DraftPreview {
  workflow: Workflow;
  path: string;
  fields: StageFields[];
  stageErrors: Map<string, string[]>;
  errors: string[];
}

function countStageReadyOutputs(stage: RunStage, runState?: RunState | null): number {
  if (!runState?.recorded_ports?.length) return 0;
  const produced = runState.recorded_ports.filter(
    record => record.direction === "output" && record.status === "produced",
  );
  if (stage.definition?.outputs?.length) {
    const producedRefs = new Set(produced.map(record => `$${record.node_id}.${record.port}`));
    return stage.definition.outputs.filter(field => producedRefs.has(field.ref)).length;
  }
  const stageNodeIds = new Set(stage.nodes.map(node => node.id));
  return produced.some(record => stageNodeIds.has(record.node_id)) ? 1 : 0;
}

function stageHasProducedOutputs(stage: RunStage, runState?: RunState | null): boolean {
  if (!runState?.recorded_ports?.length) return false;
  const stageNodeIds = new Set(stage.nodes.map(node => node.id));
  return runState.recorded_ports.some(
    record =>
      record.direction === "output" &&
      record.status === "produced" &&
      (stageNodeIds.has(record.node_id) ||
        stage.definition?.outputs?.some(
          field => field.ref === `$${record.node_id}.${record.port}`,
        )),
  );
}

function StepperContent({
  runState,
  workflowPath,
  workflowDoc,
  stages = getRunStages(runState?.workflow_snapshot ?? workflowDoc?.workflow ?? { version: 1 }, runState),
  runDiff,
  selectedNodeId: controlledNodeId,
  onSelectNode,
  getNodeMenuActions,
  editControls,
  opsMap,
  onApproved,
  onCheckpointAnswered,
  onPreviewArtifact,
}: StepperViewProps) {
  const workspace = useRef<HTMLDivElement>(null);
  const [inline, setInline] = useState(false);
  useEffect(() => {
    if (!workspace.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setInline(entry.contentRect.width < 760));
    observer.observe(workspace.current);
    return () => observer.disconnect();
  }, []);
  const opener = useRef<HTMLElement | null>(null);
  const [selection, setSelection] = useState<{ id?: string; tab: OperationTab; revision: number }>({
    id: controlledNodeId, tab: "Inputs", revision: 0,
  });
  const selectedNodeId = onSelectNode ? controlledNodeId : selection.id;
  const resetDraft = useContext(RunResetDraftContext);
  const resetting = selectedNodeId && resetDraft?.affected.has(selectedNodeId);
  useEffect(() => {
    if (resetting) setSelection(previous => ({ ...previous, id: selectedNodeId, tab: "Inputs" }));
  }, [resetting, selectedNodeId]);
  const tab = selection.id === selectedNodeId ? selection.tab : "Inputs";
  function selectOperation(id: string) {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setSelection(previous => ({ id, tab: "Inputs", revision: previous.revision + 1 }));
    onSelectNode?.(id);
  }
  useEffect(() => {
    if (selection.revision) {
      workspace.current?.querySelector<HTMLButtonElement>('.PropertiesBar button[aria-pressed="true"]')?.focus();
    }
  }, [selection.revision]);
  function closeInspector() {
    onSelectNode?.(undefined);
    setSelection({ tab: "Inputs", revision: 0 });
    opener.current?.focus();
  }
  const workflow = runState?.workflow_snapshot ?? workflowDoc?.workflow ?? { version: 1 };
  const inspector = selectedNodeId && (
    <NodeInspector key={`${selectedNodeId}-${selection.revision}`} nodeId={selectedNodeId}
      inline={inline}
      workflow={workflow} runState={runState} opsMap={opsMap ?? {}} readOnly={Boolean(runState) || !editControls}
      nodeDiff={runDiff?.nodes[selectedNodeId]} operationTab={tab}
      onChangeTab={tab => setSelection(previous => ({ ...previous, id: selectedNodeId, tab }))}
      onClose={closeInspector} onPreviewArtifact={onPreviewArtifact} {...editControls} />
  );
  const draft = runState ? undefined : workflowDoc?.workflow;
  const [preview, setPreview] = useState<DraftPreview>();
  useEffect(() => {
    if (!draft || !workflowPath) return;
    let active = true;
    const result: DraftPreview = {
      workflow: draft, path: workflowPath, fields: [], stageErrors: new Map(), errors: [],
    };
    void fetchStageFields(workflowPath, draft).then(fields => {
      if (active) setPreview({ ...result, fields });
    }).catch((error: unknown) => {
      if (!active) return;
      const validation = error instanceof StageFormError ? error : undefined;
      for (const issue of validation?.issues ?? []) {
        const stageId = issue.stage_id ?? (issue.node_id ? stageOfNode(draft, issue.node_id) : undefined);
        if (stageId !== undefined) {
          const messages = result.stageErrors.get(stageId) ?? [];
          messages.push(issue.message);
          result.stageErrors.set(stageId, messages);
        } else {
          result.errors.push(issue.message);
        }
      }
      if (!validation?.issues?.length) {
        result.errors.push(error instanceof Error ? error.message : String(error));
      }
      setPreview({ ...result, fields: validation?.stageFields ?? [] });
    });
    return () => { active = false; };
  }, [draft, workflowPath]);
  const currentPreview = preview?.workflow === draft && preview?.path === workflowPath ? preview : undefined;

  const total = stages.reduce((count, stage) => count + stage.total, 0);
  const completed = stages.reduce((count, stage) => count + stage.completed, 0);
  const cached = stages.flatMap(stage => stage.nodes)
    .filter(node => !node.spec?.meta?.superseded_by && node.state?.cache_hit).length;
  const percent = total > 0 ? Math.round((completed / total) * 100) : 0;
  const hasWaitingStage = Boolean(runState && runState.status === "WAITING_FOR_USER" && stages.some((s) => s.status === "WAITING"));
  const frontierStageId = runState
    ? (stages.find(stage => stage.status === "WAITING" || stage.actions.length > 0)?.id ??
       stages.find(stage => stage.status === "FAILED")?.id ??
       stages.find(stage => stage.status === "RUNNING")?.id ??
       [...stages].reverse().find(stage => stage.completed > 0 || stageHasProducedOutputs(stage, runState))?.id ??
       stages.at(-1)?.id)
    : undefined;

  return (
    <div ref={workspace} className="stepper-workspace flex h-full min-h-0">
      <div className="min-w-0 flex-1 space-y-3 overflow-y-auto p-3">
        {runState ? (
          <div className="space-y-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3 text-xs">
            <div className="flex flex-wrap items-center gap-3">
              <strong>Overall Progress</strong>
              <span className="text-[var(--text-secondary)]">{completed} of {total} nodes completed ({percent}%)</span>
              {cached > 0 && <span className="status-badge READY">{cached} {cached === 1 ? "node" : "nodes"} cache hit</span>}
            </div>
            <div className="h-1.5 overflow-hidden rounded bg-[var(--bg-panel-secondary)]" aria-hidden="true">
              <div className="h-full bg-[var(--color-status-success)]" style={{ width: `${percent}%` }} />
            </div>
          </div>
        ) : (
          <p data-testid="stepper-draft-banner" className="text-xs text-[var(--text-secondary)]">Draft</p>
        )}
        {Boolean(currentPreview?.errors.length) && (
          <ul role="alert" className="text-xs text-[var(--color-error)]">
            {currentPreview?.errors.map(message => <li key={message}>{message}</li>)}
          </ul>
        )}
        {stages.map(stage => {
          const hasSelectedNodeInStage = Boolean(selectedNodeId && stageOfNode(workflow, selectedNodeId) === stage.id);
          const fields = currentPreview?.fields.find(field => field.stage_id === stage.id);
          const errors = currentPreview?.stageErrors.get(stage.id);
          return (
            <StageCard key={JSON.stringify([runState?.id, stage.id])}
              isFrontier={!runState || stages.length === 1 || stage.id === frontierStageId}
              readyOutputCount={countStageReadyOutputs(stage, runState)}
              stage={stage} run={runState} getNodeMenuActions={getNodeMenuActions}
              inlineInspector={inline && hasSelectedNodeInStage ? inspector : undefined}
              isWaitingFocus={hasWaitingStage && stage.status === "WAITING"}
              dimmed={hasWaitingStage && stage.status !== "WAITING" && !hasSelectedNodeInStage}
              hasDraftErrors={Boolean(errors)}
              runDiff={runState ? runDiff : undefined} selectedNodeId={selectedNodeId} onSelectNode={selectOperation} onViewLogs={selectOperation} opsMap={opsMap}>
              {runState ? (
                <StageRunContent run={runState} stage={stage} opsMap={opsMap} onApproved={onApproved}
                  onCheckpointAnswered={onCheckpointAnswered} onPreviewArtifact={onPreviewArtifact} />
              ) : draft && workflowPath && (
                <section aria-label="Inputs" className="space-y-2">
                  <h3 className="text-[length:var(--font-size-sm)] font-semibold">Inputs</h3>
                  {errors && (
                    <ul role="alert" className="text-xs text-[var(--color-error)]">
                      {errors.map(message => <li key={message}>{message}</li>)}
                    </ul>
                  )}
                  {fields?.inputs.length ? (
                    <StageInputForm fields={fields.inputs} />
                  ) : !currentPreview ? (
                    <p role="status" className="text-xs">Loading stage fields…</p>
                  ) : !errors && !currentPreview.errors.length && (
                    <p className="text-xs text-[var(--text-secondary)]">No run inputs for this stage.</p>
                  )}
                </section>
              )}
            </StageCard>
          );
        })}
      </div>
      {!inline && inspector}
    </div>
  );
}

export function StepperView(props: StepperViewProps) {
  return (
    <ProgressClock nodes={props.runState?.nodes}>
      <StepperContent {...props} />
    </ProgressClock>
  );
}
