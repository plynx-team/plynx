import { useEffect, useRef, useState, type ReactNode } from "react";
import { cancelRun, duplicateRun, fetchRunState, updateRunTitle } from "../api/client";
import type { RunState, RunSummary } from "../api/types.gen";
import { clipboardAction, RowActionMenu } from "./ActionMenu";
import { canCancelRun, isRunIdle } from "./runEligibility";
import { runDisplayName, RunTitleForm } from "./RunTitle";

export function RunHistoryRow({ run, onUpdated, onDuplicated, className, children }: {
  run: RunSummary;
  onUpdated: (state: RunState) => void;
  onDuplicated: (childId: string) => Promise<void>;
  className: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<RunState>();
  const [rename, setRename] = useState<RunState>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const { id, status, cancel_requested } = run;

  useEffect(() => {
    if (!open) return;
    let current = true;
    void fetchRunState(id).then(state => {
      if (current && state.id === id) setTarget(state);
    }).catch(err => {
      if (current) setError(err instanceof Error ? err.message : String(err));
    });
    return () => { current = false; };
  }, [open, id, status, cancel_requested]);

  useEffect(() => {
    if (!rename) return;
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, [rename]);

  async function recheck(eligible: (state: RunState) => boolean, action: string) {
    const latest = await fetchRunState(id);
    if (latest.id !== id) throw new Error(`Run ${id} is no longer available.`);
    if (!eligible(latest)) {
      onUpdated(latest);
      throw new Error(`Run ${id} is no longer eligible for ${action}.`);
    }
    return latest;
  }

  async function manage(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const name = runDisplayName(run);
  const idle = target && isRunIdle(target);
  const cancelable = target && canCancelRun(target);
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = `/runs/${encodeURIComponent(id)}`;

  return (
    <>
      <RowActionMenu label={`Run ${name}`} buttonLabel={`Actions for run ${name}`} className={className}
        onOpenChange={next => {
          setOpen(next);
          if (next) { setTarget(undefined); setError(""); }
        }}
        actions={[
          { label: "Rename run", disabled: busy || !idle, select: () => void manage(async () => {
            setRename(await recheck(isRunIdle, "rename"));
          }) },
          { label: "Duplicate run", disabled: busy || !idle, select: () => void manage(async () => {
            await recheck(isRunIdle, "duplication");
            const child = await duplicateRun(id);
            await onDuplicated(child.run_id);
          }) },
          clipboardAction("Copy run ID", id, setError),
          clipboardAction("Copy run URL", url.href, setError),
          clipboardAction("Copy resume command", `plynx resume ${id}`, setError),
          { label: "Cancel run", disabled: busy || !cancelable, select: () => void manage(async () => {
            await recheck(canCancelRun, "cancellation");
            await cancelRun(id);
            onUpdated(await fetchRunState(id));
          }) },
        ]}>
        {children}
      </RowActionMenu>
      {error && <p role="alert" className="px-2 text-xs text-[var(--color-error)]">{error}</p>}
      {rename && <dialog ref={dialog} aria-label={`Rename run ${name}`}
        className="m-auto w-80 max-w-[90vw] space-y-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 text-[var(--text-primary)] backdrop:bg-[var(--bg-overlay)]"
        onCancel={event => { event.preventDefault(); setRename(undefined); }}>
        <h2 className="text-sm font-semibold">Rename run</h2>
        <RunTitleForm run={rename} fullWidth onCancel={() => setRename(undefined)}
          onSaved={state => { onUpdated(state); setRename(undefined); }}
          saveTitle={async (runId, title) => {
            await recheck(isRunIdle, "rename");
            return updateRunTitle(runId, title);
          }} />
      </dialog>}
    </>
  );
}
