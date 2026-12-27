import type { RunState, RunSummary } from "../api/types.gen";

type RunActivity = Pick<RunSummary, "status" | "cancel_requested"> & Partial<Pick<RunState, "nodes">>;

export function isRunIdle(run: RunActivity): boolean {
  return run.status !== "RUNNING" &&
    !(run.cancel_requested && (run.status === "PENDING" || run.status === "WAITING_FOR_USER")) &&
    !Object.values(run.nodes ?? {}).some(node => node.status === "RUNNING" || node.status === "BUILDING_ENVIRONMENT");
}

export function canCancelRun(run: RunActivity): boolean {
  return !run.cancel_requested && (run.status === "RUNNING" || run.status === "WAITING_FOR_USER");
}

export function canResetRunNode(run: RunState, nodeId: string): boolean {
  return isRunIdle(run) && Object.hasOwn(run.nodes, nodeId) &&
    !run.workflow_snapshot?.nodes?.[nodeId]?.meta?.superseded_by;
}
