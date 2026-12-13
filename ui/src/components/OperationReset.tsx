import { useEffect, useRef, useState } from "react";
import { applyReset, fetchRunState, previewReset } from "../api/client";
import type { ResetPlan, RunState } from "../api/types.gen";
import { ToolbarButton } from "./ControlPanel";

interface OperationResetProps {
  run: RunState;
  nodeId: string;
  onRunUpdated: (run: RunState) => void;
}

export function OperationReset({ run, nodeId, onRunUpdated }: OperationResetProps) {
  const [error, setError] = useState("");
  useEffect(() => {
    setError("");
  }, [run.id, nodeId]);

  const resets = run.decisions.filter(d => d.kind === "node_reset");
  const eligible = ["PENDING", "WAITING_FOR_USER", "SUCCESS", "FAILED", "CANCELED"].includes(run.status)
    && !run.workflow_snapshot?.nodes?.[nodeId]?.meta?.superseded_by
    && !Object.values(run.nodes).some(n => n.status === "RUNNING" || n.status === "BUILDING_ENVIRONMENT");

  if (!run.nodes[nodeId]) return null;
  if (!eligible) return error ? <p role="alert">{error}</p> : null;
  return <>
    <ResetAction key={JSON.stringify([run.id, nodeId, resets.at(-1)?.occurrence_id])}
      runId={run.id} nodeId={nodeId} onRunUpdated={onRunUpdated} onError={setError} />
    {error && <p role="alert">{error}</p>}
  </>;
}

export function ResetReceipts({ run, nodeId }: Pick<OperationResetProps, "run" | "nodeId">) {
  const receipts = run.decisions.filter(d => d.reset?.affected_nodes.includes(nodeId));
  if (!receipts.length) return null;
  return <div className="py-2 text-xs [overflow-wrap:anywhere]">
    <details open={run.status === "PENDING" || undefined}>
      <summary className="cursor-pointer">Reset receipts ({receipts.length})</summary>
      <ol className="space-y-2 py-2">{receipts.map(d => <li key={d.occurrence_id}>
        <strong>Reset applied · decision {d.sequence}</strong>
        <p>Selected roots: {d.reset?.roots.join(", ")}</p>
        <p>Affected nodes: {d.reset?.affected_nodes.join(", ")}</p>
        <code>{d.occurrence_id}</code>
      </li>)}</ol>
    </details>
  </div>;
}

function ResetAction({ runId, nodeId, onRunUpdated, onError }: {
  runId: string;
  nodeId: string;
  onRunUpdated: (run: RunState) => void;
  onError: (message: string) => void;
}) {
  const [plan, setPlan] = useState<ResetPlan>();
  const [reviewWrites, setReviewWrites] = useState(false);
  const [busy, setBusy] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!plan || !element) return;
    element.showModal();
    return () => element.close();
  }, [plan]);

  function dismiss() {
    dialog.current?.close();
    setPlan(undefined);
  }

  async function submit() {
    if (busy) return;
    setBusy(true);
    onError("");
    try {
      if (!plan) {
        setReviewWrites(false);
        setPlan(await previewReset(runId, { roots: [nodeId] }));
      } else if (plan.external_writes.length && !reviewWrites) {
        setReviewWrites(true);
      } else {
        const result = await applyReset(runId, {
          roots: plan.roots, plan_id: plan.plan_id, acknowledged_writes: plan.external_writes,
        });
        setPlan(undefined);
        onRunUpdated(result.run);
      }
    } catch (err) {
      setPlan(undefined);
      onError(err instanceof Error ? err.message : String(err));
      const latest = await fetchRunState(runId).catch(() => undefined);
      if (latest) onRunUpdated(latest);
    } finally {
      setBusy(false);
    }
  }

  const affected = plan ? [...new Set([...plan.roots, ...plan.downstream_nodes, ...plan.validators])] : [];
  const fields = Object.values(plan?.stage_input_fields ?? {}).flat();
  const title = reviewWrites ? "Acknowledge external writes" : `Reset ${nodeId}?`;
  return <>
    <ToolbarButton icon="rotate-ccw" text={busy && !plan ? "Loading reset preview…" : "Reset Operation"}
      variant="danger" aria-haspopup="dialog" aria-busy={busy} onClick={() => void submit()} />
    {plan && <dialog ref={dialog} aria-label={title}
      onCancel={event => { event.preventDefault(); if (!busy) dismiss(); }}
      className="m-auto max-h-[85vh] w-96 max-w-[90vw] space-y-3 overflow-y-auto rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 text-[var(--text-primary)] shadow-[var(--shadow-modal)] backdrop:bg-[var(--bg-overlay)]">
      <h2 className="text-sm font-semibold">{title}</h2>
      {!reviewWrites && <>
        <p>These operations will return to pending. Choose Resume Run when you’re ready to continue.</p>
        <ul aria-label="Operations to reset" className="list-disc pl-5">
          {affected.map(id => <li key={id}><code>{id}</code>{plan.validators.includes(id) && " (stage validator)"}</li>)}
        </ul>
        {fields.length > 0 && <p>Stage inputs to review: {fields.map(f => f.ref).join(", ")}</p>}
        {plan.stage_approvals.length > 0 && <p>Stage approvals to reopen: {plan.stage_approvals.join(", ")}</p>}
      </>}
      {plan.external_writes.length > 0 && <div>
        <p>{reviewWrites ? "Resuming can repeat these external writes." : "Affected external writes"}</p>
        <ul className="list-disc pl-5">{plan.external_writes.map(w => <li key={w.node_id}><code>{w.node_id} ({w.op})</code></li>)}</ul>
      </div>}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className="control-button" disabled={busy} onClick={dismiss}>Cancel reset</button>
        <button type="button" className="control-button danger" disabled={busy} onClick={() => void submit()}>
          {reviewWrites ? "Acknowledge writes and reset" : "Confirm reset"}
        </button>
      </div>
    </dialog>}
  </>;
}
