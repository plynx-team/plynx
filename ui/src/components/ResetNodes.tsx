import { useState } from "react";
import { previewReset, resetRun } from "../api/client";
import type { ResetPlan, RunState } from "../api/types.gen";
import { ControlButton } from "./ControlPanel";

interface ResetNodesProps {
  run: RunState;
  nodeIds: string[];
  selectedNodeId?: string;
  onRefresh: () => void;
}

export function ResetNodes({ run, nodeIds, selectedNodeId, onRefresh }: ResetNodesProps) {
  const [selection, setSelection] = useState<string[] | null>(null);
  const [plan, setPlan] = useState<ResetPlan | null>(null);
  const [confirmWrites, setConfirmWrites] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const eligible = ["WAITING_FOR_USER", "FAILED", "CANCELED", "SUCCESS"].includes(run.status) &&
    Object.values(run.nodes).every(node => node.status !== "RUNNING" && node.status !== "BUILDING_ENVIRONMENT");

  async function submit() {
    if (!selection?.length) return;
    if (plan?.writes.length && !confirmWrites) {
      setConfirmWrites(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (plan) {
        await resetRun(run.id, {
          nodes: selection,
          plan_id: plan.plan_id,
          acknowledge_writes: confirmWrites,
        });
        close();
        onRefresh();
      } else {
        setPlan(await previewReset(run.id, selection));
      }
    } catch (err) {
      setPlan(null);
      setConfirmWrites(false);
      setError(err instanceof Error ? err.message : String(err));
      onRefresh();
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setSelection(null);
    setPlan(null);
    setError(null);
    setConfirmWrites(false);
  }

  if (!selection) {
    if (!eligible || nodeIds.length === 0) return null;
    return <ControlButton icon="rotate-ccw" text="Reset nodes" onClick={() =>
      setSelection(selectedNodeId && nodeIds.includes(selectedNodeId) ? [selectedNodeId] : [])
    } />;
  }

  return (
    <section aria-label="Reset nodes" className="max-h-[48vh] space-y-2 overflow-y-auto border-b p-3 text-xs">
      {error && <p role="alert">{error}</p>}
      {plan ? (
        confirmWrites ? (
          <>
            <p>Rerunning can repeat these external writes.</p>
            <ul>{plan.writes.map(write => <li key={write.node_id}>{write.node_id} · {write.op}</li>)}</ul>
          </>
        ) : (
          <>
            <p>These nodes will return to pending. Resume the run to execute them again.</p>
            <ul aria-label="Affected nodes">
              {[...new Set([...plan.roots, ...plan.downstream, ...plan.validators])].map(id => <li key={id}>{id}</li>)}
            </ul>
            {Object.keys(plan.stage_inputs).length > 0 && <p>Input review · {
              Object.values(plan.stage_inputs).flat().map(field => field.label).join(", ")
            }</p>}
            {plan.approvals.length > 0 && <p>Approvals · {plan.approvals.join(", ")}</p>}
          </>
        )
      ) : (
        <fieldset disabled={busy}>
          <legend>Select nodes to reset</legend>
          <div className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {nodeIds.map(id => <label key={id} className="flex items-center gap-2">
              <input type="checkbox" checked={selection.includes(id)} onChange={event => {
                const checked = event.target.checked;
                setSelection(previous => checked ? [...(previous ?? []), id] : (previous ?? []).filter(node => node !== id));
              }} />
              {id}
            </label>)}
          </div>
        </fieldset>
      )}
      <div className="flex gap-2">
        <button type="button" className="control-button" disabled={busy} onClick={close}>Cancel reset</button>
        <button type="button" className="control-button" disabled={busy || !selection.length || !eligible} onClick={() => void submit()}>
          {confirmWrites ? "Acknowledge writes and reset" : plan ? "Confirm reset" : "Preview reset"}
        </button>
      </div>
    </section>
  );
}
