import { useEffect, useState } from "react";
import { fetchStageFields, StageFormError } from "../api/client";
import type { OpEntry, RunState, StageFields, Workflow, WorkflowDocument } from "../api/types.gen";
import { StageInputForm } from "../components/StageInputForm";
import { StageRunContent } from "../components/StageRunContent";
import { getRunStages, stageOfNode, type RunStage } from "../components/runStages";
import type { ArtifactPreviewTarget } from "../graph/NodeInspector";
import type { WorkflowRunDiff } from "../graph/runDiff";
import { StageCard } from "./StageCard";

export interface StepperViewProps {
  runState?: RunState | null;
  workflowPath?: string;
  workflowDoc?: WorkflowDocument | null;
  stages?: RunStage[];
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  onSelectNode?: (nodeId: string) => void;
  onViewLogs?: (nodeId: string) => void;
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

export function StepperView({
  runState,
  workflowPath,
  workflowDoc,
  stages = getRunStages(runState?.workflow_snapshot ?? workflowDoc?.workflow ?? { version: 1 }, runState),
  runDiff,
  selectedNodeId,
  onSelectNode,
  onViewLogs,
  opsMap,
  onApproved,
  onCheckpointAnswered,
  onPreviewArtifact,
}: StepperViewProps) {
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
  const initialStage = stages.find(stage => stage.status === "WAITING" || stage.status === "FAILED") ??
    stages.find(stage => stage.status === "RUNNING") ?? stages.at(-1);

  return (
    <div className="space-y-3 p-3">
      {runState ? (
        <div className="space-y-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <strong>Overall Progress</strong>
            <span className="font-mono text-[var(--text-secondary)]">{completed} of {total} nodes completed ({percent}%)</span>
            {cached > 0 && <span className="status-badge READY">{cached} {cached === 1 ? "node" : "nodes"} cache hit</span>}
          </div>
          <div className="h-1.5 overflow-hidden rounded bg-[var(--bg-panel-secondary)]" aria-hidden="true">
            <div className="h-full bg-[var(--color-status-success)]" style={{ width: `${percent}%` }} />
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span data-testid="stepper-draft-banner" className="status-badge">Draft</span>
          <span className="text-[var(--text-secondary)]">Inputs are read-only until you start a run.</span>
        </div>
      )}
      {Boolean(currentPreview?.errors.length) && (
        <ul role="alert" className="text-xs text-[var(--color-error)]">
          {currentPreview?.errors.map(message => <li key={message}>{message}</li>)}
        </ul>
      )}
      {stages.map(stage => {
        const fields = currentPreview?.fields.find(field => field.stage_id === stage.id);
        const errors = currentPreview?.stageErrors.get(stage.id);
        return (
          <StageCard key={JSON.stringify([runState?.id, stage.id])}
            hasReadyOutput={runState?.recorded_ports?.some(record =>
              record.direction === "output" && record.status === "produced" &&
              (stage.definition?.outputs?.length
                ? stage.definition.outputs.some(field => field.ref === `$${record.node_id}.${record.port}`)
                : stage.nodes.some(node => node.id === record.node_id))
            )} stage={stage} hasDraftErrors={Boolean(errors)}
            initiallyOpen={!runState || stages.length === 1 || stage === initialStage}
            runDiff={runState ? runDiff : undefined} selectedNodeId={selectedNodeId} onSelectNode={onSelectNode} onViewLogs={onViewLogs} opsMap={opsMap}>
            {runState ? (
              <StageRunContent run={runState} stage={stage} onApproved={onApproved}
                onCheckpointAnswered={onCheckpointAnswered} onPreviewArtifact={onPreviewArtifact} />
            ) : draft && workflowPath && (
              <section aria-label="Inputs" className="space-y-2">
                <h3 className="text-xs font-semibold">Inputs</h3>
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
  );
}
