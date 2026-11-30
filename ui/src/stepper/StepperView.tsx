import type { OpEntry, RunState, WorkflowDocument } from "../api/types.gen";
import { FeatherIcon } from "../components/FeatherIcon";
import { StageRunContent } from "../components/StageRunContent";
import { getRunStages, type RunStage } from "../components/runStages";
import type { ArtifactPreviewTarget } from "../graph/NodeInspector";
import type { WorkflowRunDiff } from "../graph/runDiff";
import { StageCard } from "./StageCard";

export interface StepperViewProps {
  runState?: RunState | null;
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

export function StepperView({
  runState,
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
  const total = stages.reduce((count, stage) => count + stage.total, 0);
  const completed = stages.reduce((count, stage) => count + stage.completed, 0);
  const cached = stages.flatMap(stage => stage.nodes)
    .filter(node => !node.spec?.meta?.superseded_by && node.state?.cache_hit).length;
  const percent = total > 0 ? Math.round((completed / total) * 100) : 0;
  const initialStage = stages.find(stage => stage.status === "WAITING" || stage.status === "FAILED") ??
    stages.find(stage => stage.status === "RUNNING") ?? stages.at(-1);

  return (
    <div className="space-y-3 p-3">
      <div className="space-y-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3 text-xs">
        {runState ? (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <strong>Overall Progress</strong>
              <span className="font-mono text-[var(--text-secondary)]">{completed} of {total} nodes completed ({percent}%)</span>
              {cached > 0 && <span className="status-badge READY">{cached} {cached === 1 ? "node" : "nodes"} cache hit</span>}
            </div>
            <div className="h-1.5 overflow-hidden rounded bg-[var(--bg-panel-secondary)]" aria-hidden="true">
              <div className="h-full bg-[var(--color-status-success)]" style={{ width: `${percent}%` }} />
            </div>
          </>
        ) : (
          <div data-testid="stepper-draft-banner" className="flex items-center gap-2 font-semibold">
            <FeatherIcon name="edit-3" size={13} />
            <span>Workflow Draft (Not Running)</span>
          </div>
        )}
      </div>
      {stages.map(stage => (
        <StageCard key={stage.id} stage={stage} initiallyOpen={!runState || stages.length === 1 || stage === initialStage}
          runDiff={runDiff} selectedNodeId={selectedNodeId} onSelectNode={onSelectNode} onViewLogs={onViewLogs} opsMap={opsMap}>
          {runState && (
            <StageRunContent run={runState} stage={stage} onApproved={onApproved}
              onCheckpointAnswered={onCheckpointAnswered} onPreviewArtifact={onPreviewArtifact} />
          )}
        </StageCard>
      ))}
    </div>
  );
}
