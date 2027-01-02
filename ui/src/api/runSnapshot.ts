import type { RunEvent, RunState } from "./types.gen";
import { isStageValidatorNodeId } from "../graph/types";

export function needsRunSnapshot(event: RunEvent, snapshot: RunState): boolean {
  if (event.type === "node_log" || event.type === "node_progress") return false;
  if (event.type === "node_status") {
    if (["SUCCESS", "FAILED", "CANCELED", "BLOCKED"].includes(event.data.status)) return true;
    const nodes = snapshot.workflow_snapshot?.nodes;
    return !!nodes && !isStageValidatorNodeId(event.data.node_id) && !(event.data.node_id in nodes);
  }
  return true;
}

// If another notification arrives during a fetch, only publish the newer snapshot.
export function snapshotRefresh(
  load: () => Promise<RunState>,
  publish: (snapshot: RunState) => void,
  active: () => boolean,
) {
  let pending = false;
  let dirty = false;
  return async () => {
    dirty = true;
    if (pending) return;
    pending = true;
    try {
      while (dirty && active()) {
        dirty = false;
        const latest = await load().catch(() => undefined);
        if (latest && active() && !dirty) publish(latest);
      }
    } finally {
      pending = false;
    }
  };
}
