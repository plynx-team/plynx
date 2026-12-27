import { useState } from "react";
import { updateRunTitle } from "../api/client";
import type { RunState, RunSummary } from "../api/types.gen";
import { isRunIdle } from "./runEligibility";
import { FeatherIcon } from "./FeatherIcon";

export const MAX_RUN_TITLE_LENGTH = 120;

export function runDisplayName(run: Pick<RunSummary, "id" | "title">): string {
  return run.title?.trim() || run.id;
}

export function RunTitle({
  run,
}: {
  run: Pick<RunSummary, "id" | "title">;
}) {
  const displayTitle = runDisplayName(run);
  const tooltip = run.title?.trim() ? `${run.title.trim()} (${run.id})` : run.id;
  return (
    <span className="inline-flex min-w-0 items-center">
      <span className="truncate font-semibold" title={tooltip}>
        {displayTitle}
      </span>
    </span>
  );
}

export function EditableRunTitle({
  run,
  onSaved,
  fullWidth = false,
  iconSize = 14,
}: {
  run: Pick<RunSummary, "id" | "title" | "status" | "cancel_requested"> & Partial<Pick<RunState, "nodes">>;
  onSaved: (run: RunState) => void;
  fullWidth?: boolean;
  iconSize?: number;
}) {
  const [editing, setEditing] = useState(false);
  const idle = isRunIdle(run);
  return (
    <div className={fullWidth ? "flex flex-1 min-w-0 flex-col gap-1" : "inline-flex min-w-0 items-center gap-1.5 flex-wrap"}>
      {editing ? (
        <RunTitleForm run={run} fullWidth={fullWidth} iconSize={iconSize} disabled={!idle}
          onCancel={() => setEditing(false)}
          onSaved={updated => { setEditing(false); onSaved(updated); }} />
      ) : (
        <div className={fullWidth ? "flex w-full min-w-0 items-center justify-between gap-1.5" : "inline-flex min-w-0 items-center gap-1.5"}>
          <RunTitle run={run} />
          {idle && (
            <button type="button" aria-label="Rename run" title="Rename run"
              className="shrink-0 rounded p-0.5 hover:bg-[var(--bg-button-hover)]"
              onClick={event => { event.stopPropagation(); setEditing(true); }}>
              <FeatherIcon name="edit-3" size={iconSize} />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function RunTitleForm({ run, onSaved, onCancel, fullWidth, iconSize = 14, disabled, saveTitle = updateRunTitle }: {
  run: Pick<RunSummary, "id" | "title">;
  onSaved: (run: RunState) => void;
  onCancel: () => void;
  fullWidth?: boolean;
  iconSize?: number;
  disabled?: boolean;
  saveTitle?: typeof updateRunTitle;
}) {
  const [draft, setDraft] = useState(run.title ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    if (saving || disabled) return;
    setSaving(true);
    setError("");
    try {
      onSaved(await saveTitle(run.id, draft.trim() || null));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className={fullWidth ? "w-full min-w-0" : "inline-flex min-w-0 flex-wrap items-center gap-1.5"}>
      <form
        className={
          fullWidth
            ? "flex w-full min-w-0 items-center gap-1"
            : "inline-flex min-w-0 items-center gap-1"
        }
        onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.stopPropagation();
            event.preventDefault();
            if (!saving) onCancel();
          }
        }}
      >
        <input
          autoFocus
          aria-label="Run title"
          type="text"
          placeholder={run.id}
          className="h-6 min-w-0 flex-1 px-1.5 text-xs"
          maxLength={MAX_RUN_TITLE_LENGTH}
          value={draft}
          readOnly={saving || disabled}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button
          type="submit"
          aria-label="Save title"
          title="Save title"
          className="shrink-0 rounded p-0.5 hover:bg-[var(--bg-button-hover)]"
          disabled={saving || disabled}
        >
          <FeatherIcon name="check" size={iconSize} />
        </button>
        <button
          type="button"
          aria-label="Cancel rename"
          title="Cancel rename"
          className="shrink-0 rounded p-0.5 hover:bg-[var(--bg-button-hover)]"
          disabled={saving}
          onClick={(event) => {
            event.stopPropagation();
            onCancel();
          }}
        >
          <FeatherIcon name="x" size={iconSize} />
        </button>
      </form>
      {error && (
        <span
          role="alert"
          className="text-[11px] text-[var(--color-status-failed)]"
          onClick={(event) => event.stopPropagation()}
        >
          {error}
        </span>
      )}
    </div>
  );
}
