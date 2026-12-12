import { useState } from "react";
import { applyReset, fetchRunState, previewReset } from "../api/client";
import type { ResetPlan, RunState } from "../api/types.gen";

export function RunReset({ run, onRunUpdated }: {
  run: RunState;
  onRunUpdated: (run: RunState) => void;
}) {
  const [open, setOpen] = useState(false);
  const [roots, setRoots] = useState<string[]>([]);
  const [plan, setPlan] = useState<ResetPlan>();
  const [reviewWrites, setReviewWrites] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const eligible = ["PENDING", "WAITING_FOR_USER", "SUCCESS", "FAILED", "CANCELED"].includes(run.status);
  const receipts = run.decisions.filter(d => d.kind === "node_reset" && d.reset);
  const nodes = Object.keys(run.nodes).filter(id => !run.workflow_snapshot?.nodes?.[id]?.meta?.superseded_by);

  const impact: [string, string[]][] = plan ? [
    ["Selected roots", plan.roots],
    ["Affected consumers", plan.downstream_nodes],
    ["Validators", plan.validators],
    ["Stage inputs", Object.values(plan.stage_input_fields).flat().map(field => field.ref)],
    ["Stage approvals", plan.stage_approvals],
  ] : [];

  function close() {
    setOpen(false);
    setRoots([]);
    setPlan(undefined);
    setReviewWrites(false);
    setError("");
  }

  async function submit() {
    setBusy(true);
    setError("");
    try {
      if (!plan) {
        setPlan(await previewReset(run.id, { roots }));
      } else if (plan.external_writes.length && !reviewWrites) {
        setReviewWrites(true);
      } else {
        const result = await applyReset(run.id, {
          roots: plan.roots, plan_id: plan.plan_id,
          acknowledged_writes: reviewWrites ? plan.external_writes : [],
        });
        close();
        onRunUpdated(result.run);
      }
    } catch (err) {
      setPlan(undefined);
      setReviewWrites(false);
      setError(err instanceof Error ? err.message : String(err));
      const latest = await fetchRunState(run.id).catch(() => undefined);
      if (latest) onRunUpdated(latest);
    } finally {
      setBusy(false);
    }
  }

  if (!eligible && !receipts.length && !error) return null;
  return <section aria-label="Node reset" className="max-h-[45%] shrink-0 overflow-y-auto border-b border-[var(--border-subtle)] px-3 py-2 text-xs">
    {receipts.length > 0 && <details key={receipts.length} open={run.status === "PENDING" || undefined}>
      <summary className="cursor-pointer">Reset receipts ({receipts.length})</summary>
      <ol className="space-y-2 py-2">{receipts.map(d => <li key={d.occurrence_id}>
        <strong>Reset applied · decision {d.sequence}</strong>
        <p>Selected roots: {d.reset?.roots.join(", ")}</p>
        <p>Affected nodes: {d.reset?.affected_nodes.join(", ")}</p>
        <code className="break-all">{d.occurrence_id}</code>
      </li>)}</ol>
    </details>}
    {eligible && !open && <button className="control-button" onClick={() => setOpen(true)}>Reset nodes</button>}
    {error && <p role="alert">{error}</p>}
    {eligible && open && <fieldset disabled={busy} className="space-y-2">
      <legend className="font-semibold">{reviewWrites ? "Acknowledge external writes" : plan ? "Review reset" : "Select reset roots"}</legend>
      {!plan ? <div className="flex flex-wrap gap-3">{nodes.map(id =>
        <label key={id}><input type="checkbox" checked={roots.includes(id)}
          onChange={event => setRoots(event.target.checked ? [...roots, id] : roots.filter(node => node !== id))} /> {id}</label>
      )}</div> : <>
        {!reviewWrites && <dl>
          {impact.map(([label, ids]) => <div key={label} className="flex gap-2">
            <dt>{label}</dt><dd>{ids.join(", ") || "None"}</dd>
          </div>)}
        </dl>}
        {plan.external_writes.length > 0 && <div>
          <p>{reviewWrites ? "Resuming can repeat these external writes." : "Affected external writes"}</p>
          <ul>{plan.external_writes.map(w => <li key={w.node_id}><code>{w.node_id} ({w.op})</code></li>)}</ul>
        </div>}
      </>}
      <div className="flex gap-2">
        <button className="control-button" onClick={close}>Cancel reset</button>
        <button className="control-button" disabled={!roots.length} onClick={() => void submit()}>
          {reviewWrites ? "Acknowledge writes and reset" : plan ? "Confirm reset" : "Preview reset"}
        </button>
      </div>
    </fieldset>}
  </section>;
}
