import { useEffect, useRef, useState, type ReactNode } from "react";
import type { OpEntry, RunState } from "../api/types.gen";
import type { RunStage } from "../components/runStages";
import type { WorkflowRunDiff } from "../graph/runDiff";
import type { MenuAction } from "../components/ActionMenu";
import { StageActivity } from "../components/StageActivity";
import { NodeRow } from "./NodeRow";

export function StageStatus({
  stage,
  readyOutputCount = 0,
}: {
  stage: RunStage;
  readyOutputCount?: number;
}) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <span className={`status-badge ${stage.status}`}>{stage.status}</span>
      {stage.blocker && <span>{stage.blocker}</span>}
      <span className="text-[var(--text-secondary)]">{stage.completed}/{stage.total} completed</span>
      {stage.running > 0 && <span className="text-[var(--text-secondary)]">{stage.running} running</span>}
      {readyOutputCount > 0 && (
        <span className="text-[var(--text-secondary)]">
          {readyOutputCount} {readyOutputCount === 1 ? "output" : "outputs"}
        </span>
      )}
    </span>
  );
}

export function StageCard({
  stage, run, inlineInspector, isFrontier, readyOutputCount = 0, hasDraftErrors, dimmed, isWaitingFocus, runDiff, selectedNodeId, onSelectNode, onViewLogs, opsMap, getNodeMenuActions, children,
}: {
  stage: RunStage;
  run?: RunState | null;
  inlineInspector?: ReactNode;
  isFrontier: boolean;
  readyOutputCount?: number;
  hasDraftErrors?: boolean;
  dimmed?: boolean;
  isWaitingFocus?: boolean;
  runDiff?: WorkflowRunDiff | null;
  selectedNodeId?: string;
  onSelectNode?: (nodeId: string) => void;
  onViewLogs?: (nodeId: string) => void;
  opsMap?: Record<string, OpEntry>;
  getNodeMenuActions?: (nodeId: string) => MenuAction[];
  children?: ReactNode;
}) {
  const attention = stage.actions.at(-1)?.id ??
    (stage.status === "FAILED" || stage.status === "WAITING" ? stage.status : null) ??
    (hasDraftErrors ? "draft-errors" : null);
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const showInline = Boolean(inlineInspector);
  const manuallyToggled = useRef(false);
  const [open, setOpen] = useState(() => Boolean(isFrontier || attention || hasDraftErrors || showInline));

  useEffect(() => {
    if (!manuallyToggled.current && !showInline) {
      setOpen(Boolean(isFrontier || attention || hasDraftErrors));
    }
  }, [isFrontier, attention, hasDraftErrors, showInline]);

  useEffect(() => {
    if (showInline && detailsRef.current) {
      setOpen(true);
      detailsRef.current.open = true;
    }
  }, [showInline]);
  const validator = stage.definition?.validator;
  const failureId = stage.failedNode?.id;
  return (
    <details
      data-testid={`stage-card-${stage.id}`}
      data-dimmed={dimmed ? "true" : undefined}
      data-waiting-focus={isWaitingFocus ? "true" : undefined}
      open={open}
      onToggle={event => {
        if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
      }}
      className={`rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)]${dimmed ? " stage-card-dimmed" : ""}${isWaitingFocus ? " stage-card-waiting-focus" : ""}`}
    >
      <summary onClick={() => { manuallyToggled.current = true; }} className="cursor-pointer rounded bg-[var(--bg-header)] px-3 py-2">
        <h2 className="inline text-[length:var(--font-size-base)] font-semibold [overflow-wrap:anywhere]">{stage.title}</h2>
        {stage.status !== "DRAFT" && (
          <span className="block pt-1 pl-4"><StageStatus stage={stage} readyOutputCount={readyOutputCount} /></span>
        )}
        {hasDraftErrors && <span className="ml-2 text-xs text-[var(--color-error)]">Check inputs</span>}
      </summary>
      <div className="space-y-3 p-2.5">
        {children}
        {failureId && onViewLogs && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="min-w-0 truncate" title={stage.failedNode?.state?.error ?? undefined}>
              <code>{failureId}</code> · {stage.failedNode?.state?.error?.split("\n").find(Boolean) || "Operation failed"}
            </span>
            <button type="button" onClick={() => {
              if (detailsRef.current) detailsRef.current.open = true;
              onViewLogs(failureId);
            }} className="control-button">View failure logs</button>
          </div>
        )}
        {(stage.nodes.length > 0 || stage.validator || stage.definition?.require_approval || stage.decisions.length > 0 || stage.actions.length > 0) && (
          <details ref={detailsRef}>
            <summary className="cursor-pointer text-xs font-semibold">Technical details</summary>
            <div className="mt-2 space-y-1">
              {(stage.nodes.length > 0 || stage.validator) && <h3 className="text-xs font-semibold">Operations</h3>}
              {[...stage.nodes, ...(stage.validator ? [stage.validator] : [])].map(node => (
                <NodeRow key={node.id} nodeId={node.id} nodeState={node.state} spec={node.spec}
                  opEntry={node.spec ? opsMap?.[node.spec.op] : undefined}
                  nodeDiff={runDiff?.nodes[node.id]} isSelected={selectedNodeId === node.id}
                  onSelect={onSelectNode} menuActions={getNodeMenuActions?.(node.id)}
                  validatorStageId={node.id === stage.validator?.id ? stage.id : undefined} />
              ))}
            </div>
            {inlineInspector}
            <div className="mt-3 space-y-3">
              {run && <StageActivity run={run} stage={stage} onSelectNode={onSelectNode} />}
              {(stage.definition?.require_approval || validator) && (
                <section aria-label="Stage settings" className="space-y-1 text-xs">
                  <h3 className="font-semibold">Stage settings</h3>
                  {stage.definition?.require_approval && <p>Approval required to continue</p>}
                  {validator && <dl className="grid grid-cols-[auto_1fr] gap-x-2">
                    <dt>Validator</dt><dd className="break-all"><code>{validator.op}</code></dd>
                    <dt>Validator mode</dt><dd>{validator.mode ?? "on_anomaly"}</dd>
                    <dt>Graph edits</dt><dd>{validator.allow_graph_edits ?? "confirm"}</dd>
                  </dl>}
                </section>
              )}
            </div>
          </details>
        )}
      </div>
    </details>
  );
}
