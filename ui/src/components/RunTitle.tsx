import { useState } from "react";
import { updateRunTitle } from "../api/client";
import type { RunState, RunSummary } from "../api/types.gen";
import { FeatherIcon } from "./FeatherIcon";

export const MAX_RUN_TITLE_LENGTH = 120;

function shortRunId(id: string): string {
  if (id.length <= 16) return id;
  const parts = id.split("-");
  return parts.length >= 3 ? `${parts[1]}-${parts[2]}` : id.slice(-12);
}

export function RunTitle({
  run,
  compact = false,
}: {
  run: Pick<RunSummary, "id" | "title">;
  compact?: boolean;
}) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      {run.title && (
        <span className="truncate font-semibold" title={run.title}>{run.title}</span>
      )}
      <code
        className={run.title ? "shrink-0 rounded bg-[var(--bg-app)] px-1 text-[10px] text-[var(--text-secondary)]" : "truncate"}
        title={run.id}
      >
        #{compact || run.title ? shortRunId(run.id) : run.id}
      </code>
    </span>
  );
}

export function EditableRunTitle({
  run,
  onSaved,
}: {
  run: RunState;
  onSaved: (run: RunState) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const idle = run.status !== "RUNNING";

  function cancel() {
    setDraft(null);
    setError("");
  }

  async function save() {
    if (draft === null || saving || !idle) return;
    setSaving(true);
    setError("");
    try {
      onSaved(await updateRunTitle(run.id, draft.trim() || null));
      setDraft(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="inline-flex min-w-0 items-center gap-1.5 flex-wrap">
      {draft !== null && idle ? (
        <form
          className="inline-flex min-w-0 items-center gap-1"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.stopPropagation();
              event.preventDefault();
              if (!saving) cancel();
            }
          }}
        >
          <input
            autoFocus
            aria-label="Run title"
            type="text"
            className="h-7 min-w-0 px-2 text-xs"
            maxLength={MAX_RUN_TITLE_LENGTH}
            value={draft}
            readOnly={saving}
            onChange={(event) => setDraft(event.target.value)}
          />
          <button type="submit" aria-label="Save title" title="Save title" disabled={saving}>
            <FeatherIcon name="check" size={14} />
          </button>
          <button type="button" aria-label="Cancel rename" title="Cancel rename" disabled={saving} onClick={cancel}>
            <FeatherIcon name="x" size={14} />
          </button>
        </form>
      ) : (
        <>
          <RunTitle run={run} />
          {idle && (
            <button
              type="button"
              aria-label="Rename run"
              title="Rename run"
              className="rounded p-1 hover:bg-[var(--bg-button-hover)]"
              onClick={() => setDraft(run.title ?? "")}
            >
              <FeatherIcon name="edit-3" size={14} />
            </button>
          )}
        </>
      )}
      {error && <span role="alert" className="text-[var(--color-status-failed)]">{error}</span>}
    </div>
  );
}
