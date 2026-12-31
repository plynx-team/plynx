import { useEffect, useRef, useState } from "react";
import type { RunState } from "../api/types.gen";
import { ControlButton } from "./ControlPanel";
import { resetNodeIds, type RunResetDraft } from "./runResetDraft";
import { canResetRunNode } from "./runEligibility";

interface OperationResetProps {
  run: RunState;
  nodeId?: string;
  draft: RunResetDraft;
  actionBusy?: boolean;
  onResume: () => Promise<void>;
}

export function OperationReset({ run, nodeId, draft, actionBusy, onResume }: OperationResetProps) {
  const [dialog, setDialog] = useState<"save" | "resume">();
  const [resuming, setResuming] = useState(false);
  const [resumeError, setResumeError] = useState("");
  const busy = Boolean(draft.busy || draft.uploading || actionBusy || resuming);
  const canReset = nodeId && canResetRunNode(run, nodeId);
  const canResumeSaved = run.status === "PENDING" || run.status === "FAILED" || run.status === "CANCELED"
    || (run.status === "WAITING_FOR_USER" && !run.owner_pid);
  // Both labels resume the run, which continues every unfinished operation.
  const resumeLabel = run.status === "FAILED" || run.status === "CANCELED" ? "Retry" : "Resume Run";

  async function resume(saveFirst: boolean, acknowledged = false) {
    setDialog(undefined);
    setResumeError("");
    setResuming(true);
    try {
      if (!saveFirst || await draft.save(acknowledged)) await onResume();
    } catch (err) {
      setResumeError(err instanceof Error ? err.message : String(err));
    } finally {
      setResuming(false);
    }
  }

  return <>
    {canReset && <ControlButton icon="rotate-ccw" text="Reset Operation"
      selected={draft.roots.includes(nodeId)} aria-pressed={draft.roots.includes(nodeId)} disabled={busy}
      onClick={() => draft.toggleRoot(nodeId)} />}
    {draft.dirty && <>
      <ControlButton icon="save" text="Save" variant="primary" disabled={busy || !draft.canSave}
        onClick={() => draft.plan?.external_writes.length ? setDialog("save") : void draft.save(false)} />
      <ControlButton text="Discard" disabled={busy} onClick={draft.discard} />
    </>}
    {(canResumeSaved || (draft.dirty && draft.eligible)) && <ControlButton
      icon="play" text={resumeLabel} disabled={busy}
      onClick={() => draft.dirty ? setDialog("resume") : void resume(false)} />}
    {resumeError && <p role="alert" className="text-[var(--color-error)]">{resumeError}</p>}
    {dialog && <ResetConfirmation key={draft.plan?.plan_id} mode={dialog} resumeLabel={resumeLabel} draft={draft}
      onCancel={() => setDialog(undefined)}
      onDiscard={() => { draft.discard(); setDialog(undefined); }}
      onConfirm={acknowledged => {
        if (dialog === "resume") void resume(true, acknowledged);
        else {
          setDialog(undefined);
          void draft.save(acknowledged);
        }
      }} />}
  </>;
}

function ResetConfirmation({ mode, resumeLabel, draft, onCancel, onDiscard, onConfirm }: {
  mode: "save" | "resume";
  resumeLabel: "Retry" | "Resume Run";
  draft: RunResetDraft;
  onCancel: () => void;
  onDiscard: () => void;
  onConfirm: (acknowledged: boolean) => void;
}) {
  const element = useRef<HTMLDialogElement>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  useEffect(() => {
    const dialog = element.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  function close(action: () => void) {
    element.current?.close();
    action();
  }

  const writes = draft.plan?.external_writes ?? [];
  const title = mode === "resume" ? `${resumeLabel} with unsaved changes?` : "Acknowledge external writes";
  const confirmResume = resumeLabel === "Retry" ? "Save & Retry" : "Save & Resume";
  return <dialog ref={element} role="dialog" aria-label={title}
    onCancel={event => { event.preventDefault(); close(onCancel); }}
    className="m-auto max-h-[85vh] w-96 max-w-[90vw] space-y-3 overflow-y-auto rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 text-[var(--text-primary)] shadow-[var(--shadow-modal)] backdrop:bg-[var(--bg-overlay)]">
    <h2 className="text-sm font-semibold">{title}</h2>
    {mode === "resume" && <p>{confirmResume} applies the draft before running. Discard returns to the saved run.</p>}
    {writes.length > 0 && <>
      <p>{resumeLabel === "Retry" ? "Retrying" : "Resuming"} can repeat these external writes.</p>
      <ul className="list-disc pl-5">{writes.map(write => <li key={write.node_id}><code>{write.node_id} ({write.op})</code></li>)}</ul>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} />
        Acknowledge external writes
      </label>
    </>}
    {draft.loading && <p role="status">Updating reset preview…</p>}
    {!draft.canSave && draft.error && <p role="alert">{draft.error}</p>}
    <div className="flex flex-wrap justify-end gap-2">
      <ControlButton text="Cancel" autoFocus onClick={() => close(onCancel)} />
      {mode === "resume" && <ControlButton text="Discard" onClick={() => close(onDiscard)} />}
      <ControlButton text={mode === "resume" ? confirmResume : "Save"} variant="primary"
        disabled={!draft.canSave || (writes.length > 0 && !acknowledged)} onClick={() => close(() => onConfirm(acknowledged))} />
    </div>
  </dialog>;
}

export function ResetDraftPreview({ draft }: { draft: RunResetDraft }) {
  if (!draft.dirty) return null;
  const plan = draft.plan;
  const toReset = resetNodeIds(plan);
  const fields = Object.values(plan?.stage_input_fields ?? {}).flat();
  return <section aria-label="Reset draft" className="shrink-0 max-h-40 space-y-1 overflow-auto border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2 text-xs">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <strong>Unsaved run changes</strong>
      {draft.roots.map(root => <button key={root} type="button" className="control-button"
        disabled={draft.busy || draft.uploading} aria-label={`Remove reset for ${root}`} onClick={() => draft.toggleRoot(root)}>
        <code>{root}</code> ×
      </button>)}
      {draft.loading && <span role="status">Updating reset preview…</span>}
      {draft.busy && <span role="status">Saving run changes…</span>}
      {!draft.eligible && <span role="status">Run is busy.</span>}
      {draft.error && <>
        <span role="alert" className="text-[var(--color-error)]">{draft.error}</span>
        {draft.eligible && <ControlButton text="Refresh preview" disabled={draft.busy} onClick={draft.refresh} />}
      </>}
    </div>
    {Object.keys(draft.edits).length > 0 && <p>Parameter edits: {Object.keys(draft.edits).join(", ")}</p>}
    {toReset.length > 0 && <div className="flex flex-wrap gap-x-1.5">
      <span>Planned resets:</span>
      <ul aria-label="Operations to reset" className="flex flex-wrap gap-x-2">
        {toReset.map(id => <li key={id}><code>{id}</code>{plan?.validators.includes(id) && " (stage validator)"}</li>)}
      </ul>
    </div>}
    {fields.length > 0 && <p>Stage inputs to review: {fields.map(field => field.ref).join(", ")}</p>}
    {!!plan?.stage_approvals.length && <p>Stage approvals to reopen: {plan.stage_approvals.join(", ")}</p>}
    {!!plan?.external_writes.length && <p>External writes: {plan.external_writes.map(write => write.node_id).join(", ")}</p>}
  </section>;
}

export function ResetReceipts({ run, nodeId }: { run: RunState; nodeId: string }) {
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
