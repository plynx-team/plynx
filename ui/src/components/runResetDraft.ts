import { createContext, useEffect, useState } from "react";
import { applyReset, fetchRunState, previewReset } from "../api/client";
import type { InputPortSpec, ResetPlan, ResetPreviewRequest, RunState } from "../api/types.gen";

export interface ResetField {
  port: InputPortSpec;
  prefill: unknown;
  label: string;
}
interface ResetEdit extends ResetField {
  value: unknown;
  raw?: string;
}
interface Draft {
  runId: string;
  roots: string[];
  edits: Record<string, ResetEdit>;
}

export function resetNodeIds(plan?: ResetPlan) {
  return [...(plan?.roots ?? []), ...(plan?.downstream_nodes ?? []), ...(plan?.validators ?? [])];
}

export function useRunResetDraft(run: RunState | null, onRunUpdated: (run: RunState) => void) {
  const runId = run?.id;
  const [stored, setStored] = useState<Draft>();
  const [preview, setPreview] = useState<{ draft: Draft; plan?: ResetPlan; error?: string }>();
  const [lastPlan, setLastPlan] = useState<ResetPlan>();
  const [failure, setFailure] = useState<{ draft: Draft; message: string }>();
  const [saving, setSaving] = useState<Draft>();
  const [uploadCount, setUploadCount] = useState(0);

  useEffect(() => {
    setStored(undefined);
    setLastPlan(undefined);
    setPreview(undefined);
    setFailure(undefined);
  }, [runId]);

  const draft = stored?.runId === runId ? stored : undefined;
  const eligible = Boolean(run && run.status !== "RUNNING"
    && !(run.cancel_requested && (run.status === "PENDING" || run.status === "WAITING_FOR_USER"))
    && !Object.values(run.nodes).some(node => node.status === "RUNNING" || node.status === "BUILDING_ENVIRONMENT"));
  const result = preview?.draft === draft ? preview : undefined;
  const busy = Boolean(saving?.runId === runId && saving);
  const plan = result?.plan;
  const edits = draft?.edits ?? {};
  const roots = draft?.roots ?? [];
  const error = failure?.draft === draft ? failure?.message : result?.error;

  useEffect(() => {
    if (!draft || !eligible) return;
    let active = true;
    const timer = window.setTimeout(() => {
      const overrides: Record<string, unknown> = {};
      for (const [ref, edit] of Object.entries(draft.edits)) {
        if (edit.value === undefined || (edit.port.type === "json" && typeof edit.value === "string")) {
          setPreview({ draft, error: `Enter a valid value for ${ref} or revert the edit.` });
          return;
        }
        overrides[ref] = edit.value;
      }
      const request: ResetPreviewRequest = { roots: draft.roots, overrides };
      void previewReset(draft.runId, request).then(next => {
        if (!active) return;
        setLastPlan(next);
        setPreview({ draft, plan: next });
      }).catch((err: unknown) => {
        if (active) setPreview({ draft, error: err instanceof Error ? err.message : String(err) });
      });
    }, 180);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [draft, eligible]);

  function change(update: (previous: Draft) => Draft) {
    if (!runId || busy) return;
    setStored(previous => {
      const current = previous?.runId === runId ? previous : { runId, roots: [], edits: {} };
      const next = update(current);
      return next.roots.length || Object.keys(next.edits).length ? next : undefined;
    });
  }

  function toggleRoot(nodeId: string) {
    change(previous => ({
      ...previous, roots: previous.roots.includes(nodeId)
        ? previous.roots.filter(id => id !== nodeId)
        : [...previous.roots, nodeId],
    }));
  }

  function edit(ref: string, field: ResetField, value: unknown, raw?: string) {
    change(previous => ({
      ...previous, edits: { ...previous.edits, [ref]: { ...field, value, raw } },
    }));
  }

  function revert(ref: string) {
    change(previous => {
      const edits = { ...previous.edits };
      delete edits[ref];
      return { ...previous, edits };
    });
  }

  function discard() {
    setStored(undefined);
    setLastPlan(undefined);
    setPreview(undefined);
    setFailure(undefined);
  }

  const canSave = Boolean(plan && eligible && !busy && !uploadCount);
  async function save(acknowledged: boolean): Promise<boolean> {
    if (!draft || !plan || !canSave || (plan.external_writes.length > 0 && !acknowledged)) return false;
    setSaving(draft);
    setFailure(undefined);
    try {
      const updated = await applyReset(draft.runId, {
        roots: plan.roots,
        overrides: plan.overrides,
        plan_id: plan.plan_id,
        acknowledged_writes: plan.external_writes,
      });
      setStored(previous => previous === draft ? undefined : previous);
      setLastPlan(previous => previous === plan ? undefined : previous);
      onRunUpdated(updated.run);
      return true;
    } catch (err) {
      setFailure({ draft, message: err instanceof Error ? err.message : String(err) });
      const latest = await fetchRunState(draft.runId).catch(() => undefined);
      if (latest) onRunUpdated(latest);
      return false;
    } finally {
      setSaving(undefined);
    }
  }

  return {
    roots, edits, plan, busy, uploading: uploadCount > 0, canSave, eligible, error, toggleRoot, edit, revert, discard, save,
    dirty: Boolean(draft),
    loading: Boolean(draft && eligible && !result),
    displayPlan: draft && lastPlan?.run_id === runId ? lastPlan : undefined,
    refresh: () => change(previous => ({ ...previous })),
    upload: (delta: number) => setUploadCount(count => count + delta),
  };
}

export type RunResetDraft = ReturnType<typeof useRunResetDraft>;
export const RunResetDraftContext = createContext<RunResetDraft | undefined>(undefined);
