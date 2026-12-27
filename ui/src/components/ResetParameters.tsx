import { useContext, useEffect, useId, useState } from "react";
import { previewReset } from "../api/client";
import type { ResetPlan, RunState } from "../api/types.gen";
import { ControlButton } from "./ControlPanel";
import { PortInput } from "./PortInput";
import { resetNodeIds, RunResetDraftContext, type ResetField, type RunResetDraft } from "./runResetDraft";

export function ResetDraftBadges({ nodeId }: { nodeId: string }) {
  const draft = useContext(RunResetDraftContext);
  if (!draft?.dirty) return null;
  const reset = draft.roots.includes(nodeId) || resetNodeIds(draft.displayPlan).includes(nodeId);
  const edited = Object.keys(draft.edits).some(ref => ref.startsWith(`${nodeId}.`));
  return <>
    {reset && <span className="node-diff-badge">Reset planned</span>}
    {edited && <span className="node-diff-badge">Inputs edited</span>}
  </>;
}

export function ResetParameters({ run, nodeId }: { run: RunState; nodeId: string }) {
  const draft = useContext(RunResetDraftContext);
  const [requested, setRequested] = useState(false);
  const [pendingPreview, setPendingPreview] = useState<{ run: RunState; plan?: ResetPlan; error?: string }>();
  const prefix = `${nodeId}.`;
  const pending = run.nodes[nodeId]?.status === "PENDING" && !run.workflow_snapshot?.nodes?.[nodeId]?.meta?.superseded_by;
  const canProbe = Boolean(draft?.eligible && pending && requested);
  const runId = run.id;
  useEffect(() => {
    if (!canProbe) return;
    let active = true;
    // An empty selection is invalid. Probe this node as a root to read its current schema.
    // Pending-only edits use an empty roots array in the actual draft.
    void previewReset(runId, { roots: [nodeId] }).then(plan => {
      if (active) setPendingPreview({ run, plan });
    }).catch((err: unknown) => {
      if (active) setPendingPreview({ run, error: err instanceof Error ? err.message : String(err) });
    });
    return () => { active = false; };
  }, [run, runId, nodeId, canProbe]);

  if (!draft) return null;
  const inDraft = draft.roots.includes(nodeId) || resetNodeIds(draft.displayPlan).includes(nodeId)
    || draft.displayPlan?.pending_edits?.includes(nodeId);
  const probe = canProbe && pendingPreview?.run === run ? pendingPreview : undefined;
  const plan = inDraft ? draft.displayPlan : probe?.plan;
  const fields: Record<string, ResetField> = {};
  for (const [ref, port] of Object.entries(plan?.editable_inputs ?? {})) {
    if (!ref.startsWith(prefix)) continue;
    const label = Object.values(plan?.stage_input_fields ?? {}).flat().find(field => field.ref === `$${ref}`)?.label;
    fields[ref] = { port, label: label || port.name, prefill: plan?.prefill?.[ref] };
  }
  for (const [ref, edit] of Object.entries(draft.edits)) {
    if (ref.startsWith(prefix)) fields[ref] ??= edit;
  }
  if (!inDraft && !(pending && draft.eligible) && !Object.keys(fields).length) return null;

  return <section aria-label="Reset parameters" className="PropertiesBox space-y-2 text-xs">
    <h3 className="PropertiesBoxHeader">Reset parameters</h3>
    {pending && !inDraft && !requested && draft.eligible &&
      <ControlButton text="Edit Parameters" disabled={draft.busy} onClick={() => setRequested(true)} />}
    {canProbe && !probe && !inDraft && <p role="status">Loading parameters…</p>}
    {probe?.error && !inDraft && <>
      <p role="alert">{probe.error}</p>
      <ControlButton text="Close parameter preview" onClick={() => { setRequested(false); setPendingPreview(undefined); }} />
    </>}
    {(plan || probe?.plan) && !Object.keys(fields).length && <p>No editable inputs.</p>}
    {Object.entries(fields).map(([ref, field]) => <ResetParameter key={ref} draft={draft} field={field} fieldRef={ref} />)}
  </section>;
}

function ResetParameter({ draft, field, fieldRef }: { draft: RunResetDraft; field: ResetField; fieldRef: string }) {
  const id = useId();
  const edit = draft.edits[fieldRef];
  const { port, label, prefill } = field;
  const value = edit ? edit.value : prefill;
  const readOnly = !draft.eligible || draft.busy;
  const freeText = port.type === "str" && !port.uri_kind && !port.options?.length;

  function onChange(next: unknown, raw?: string) {
    if (raw === "" && freeText) next = "";
    if (raw === "" && port.uri_kind && port.nullable) next = null;
    draft.edit(fieldRef, field, next, raw);
  }

  return <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2">
    <label className="font-semibold" htmlFor={id}>{label}</label>
    <PortInput id={id} bindingId={`reset:${fieldRef}`} port={port} value={value}
      hasValue={value !== undefined} rawText={edit?.raw} readOnly={readOnly}
      showPresets={false} allowListEditor={false} abortUploadOnUnmount
      onUploadChange={draft.upload} onChange={onChange} />
    {value === null && <p>Null</p>}
    {value === undefined && port.required && <p>Required before execution</p>}
    <div className="flex flex-wrap gap-1">
      {port.nullable && value !== null && <ControlButton text="Set null" disabled={readOnly}
        onClick={() => onChange(null)} />}
      {freeText && value == null && <ControlButton text="Use empty text" disabled={readOnly}
        onClick={() => onChange("")} />}
      {port.type === "bool" && value == null && <ControlButton text="Set false" disabled={readOnly}
        onClick={() => onChange(false)} />}
      {edit && <ControlButton text="Revert edit" disabled={draft.busy || draft.uploading} onClick={() => draft.revert(fieldRef)} />}
    </div>
  </div>;
}
