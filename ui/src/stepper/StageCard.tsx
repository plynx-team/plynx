import { useEffect, useRef, useState, type ReactNode } from "react";
import type { OpEntry } from "../api/types.gen";
import type { RunStage } from "../components/runStages";
import type { WorkflowRunDiff } from "../graph/runDiff";
import { NodeRow } from "./NodeRow";

export function StageStatus({ stage }: { stage: RunStage }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <span className={`status-badge ${stage.status}`}>{stage.status}</span>
      {stage.blocker && <span>{stage.blocker}</span>}
      <span className="font-mono text-[var(--text-secondary)]">{stage.completed}/{stage.total} completed</span>
      {stage.running > 0 && <span className="font-mono text-[var(--text-secondary)]">{stage.running} running</span>}
    </span>
  );
}

export function StageCard({
  stage, initiallyOpen, hasReadyOutput, hasDraftErrors, runDiff, selectedNodeId, onSelectNode, onViewLogs, opsMap, children,
}: {
  stage: RunStage;
  initiallyOpen: boolean;
  hasReadyOutput?: boolean;
  hasDraftErrors?: boolean;
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  onSelectNode?: (nodeId: string) => void;
  onViewLogs?: (nodeId: string) => void;
  opsMap?: Record<string, OpEntry>;
  children?: ReactNode;
}) {
  const attention = stage.actions.at(-1)?.id ??
    (stage.status === "FAILED" || stage.status === "WAITING" ? stage.status : null) ??
    (hasDraftErrors ? "draft-errors" : null);
  const [open, setOpen] = useState(initiallyOpen || Boolean(attention) || hasReadyOutput === true);

  useEffect(() => {
    if (attention) setOpen(true);
  }, [attention]);

  const manuallyToggled = useRef(false);
  useEffect(() => {
    if (hasReadyOutput && !manuallyToggled.current) setOpen(true);
  }, [hasReadyOutput]);

  const failureId = stage.failedNode?.id;
  return (
    <details
      data-testid={`stage-card-${stage.id}`}
      open={open}
      onToggle={event => {
        if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
      }}
      className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)]"
    >
      <summary onClick={() => { manuallyToggled.current = true; }} className="cursor-pointer rounded bg-[var(--bg-header)] px-3 py-2">
        <h2 className="inline text-sm font-bold">{stage.title}</h2>
        {stage.status !== "DRAFT" && (
          <span className="block pt-1 pl-4"><StageStatus stage={stage} /></span>
        )}
        {hasDraftErrors && <span className="ml-2 text-xs text-[var(--color-error)]">Check inputs</span>}
      </summary>
      <div className="space-y-4 p-3">
        {children}
        {failureId && onViewLogs && (
          <button type="button" onClick={() => onViewLogs(failureId)} className="control-button">
            View failure logs
          </button>
        )}
        {stage.nodes.length + Number(Boolean(stage.validator)) > 0 && (
          <details>
            <summary className="cursor-pointer text-xs font-semibold">Technical details</summary>
            <div className="mt-2 space-y-1">
              {[...stage.nodes, ...(stage.validator ? [stage.validator] : [])].map(node => (
                <NodeRow key={node.id} nodeId={node.id} nodeState={node.state} spec={node.spec}
                  opEntry={node.spec ? opsMap?.[node.spec.op] : undefined}
                  nodeDiff={runDiff?.nodes[node.id]} isSelected={selectedNodeId === node.id}
                  onSelect={onViewLogs ?? onSelectNode}
                  validatorStageId={node.id === stage.validator?.id ? stage.id : undefined} />
              ))}
            </div>
          </details>
        )}
      </div>
    </details>
  );
}
