import { useState } from "react";
import { duplicateRun } from "../api/client";
import type { RunState } from "../api/types.gen";
import type { RunLayoutMode } from "../graph/layout";
import { ToolbarButton } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";

export function DuplicateRunButton({ run, onDuplicated }: {
  run: RunState;
  onDuplicated: (childId: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const canceling = run.cancel_requested && (run.status === "PENDING" || run.status === "WAITING_FOR_USER");
  const available = run.status !== "RUNNING" && !canceling && !Object.values(run.nodes).some(
      node => node.status === "RUNNING" || node.status === "BUILDING_ENVIRONMENT",
    );

  async function duplicate() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const child = await duplicateRun(run.id);
      onDuplicated(child.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <ToolbarButton icon="copy" text={busy ? "Duplicating…" : "Duplicate run"} available={available}
      aria-busy={busy} onClick={() => void duplicate()} />
    {error && <span role="alert">{error}</span>}
  </>;
}

export function RunLayoutToggle({ mode, onChange }: {
  mode: RunLayoutMode;
  onChange: (mode: RunLayoutMode) => void;
}) {
  return (
    <div
      data-testid="run-layout-mode-toggle"
      className="control-toggle"
      role="group"
      aria-label="Run DAG layout mode"
    >
      <button
        type="button"
        data-testid="layout-mode-original"
        aria-pressed={mode === "original"}
        onClick={() => onChange("original")}
        className={`control-button first ${
          mode === "original" ? "selected" : ""
        }`}
        title="Original layout: lock baseline nodes to layout.snapshot.json and auto-place added nodes between upstream and downstream"
      >
        <FeatherIcon name="anchor" size={13} />
        <span className="control-button-text">Original</span>
      </button>
      <button
        type="button"
        data-testid="layout-mode-relayout"
        aria-pressed={mode === "relayout"}
        onClick={() => onChange("relayout")}
        className={`control-button last ${
          mode === "relayout" ? "selected" : ""
        }`}
        title="Re-layout full run DAG with client-side Dagre auto-layout"
      >
        <FeatherIcon name="shuffle" size={13} />
        <span className="control-button-text">Re-Layout</span>
      </button>
    </div>
  );
}
