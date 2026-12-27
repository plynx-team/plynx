import { DuplicateRunButton, RunLayoutToggle } from "./RunToolbarControls";
import type { RunLayoutMode } from "../graph/layout";
import { needsRunSnapshot, snapshotRefresh } from "../api/runSnapshot";
import { useEffect, useMemo, useState } from "react";
import {
  cancelRun,
  fetchOps,
  fetchRunState,
  fetchWorkflow,
  resumeRun,
  subscribeRunEvents,
} from "../api/client";
import { applyRunEvent, createInitialRunState } from "../api/reducer";
import type {
  OpEntry,
  RunState,
  WorkflowDocument,
} from "../api/types.gen";
import type { ArtifactPreviewTarget } from "../graph/NodeInspector";
import { computeWorkflowRunDiff } from "../graph/runDiff";
import { ArtifactPreviewDialog } from "../previewers/ArtifactPreviewDialog";
import { Link, useRouter } from "../router/Router";
import { ToolbarButton, ControlPanel, ControlSeparator } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";
import { OperationReset } from "./OperationReset";
import { RunInspector, type RunViewMode } from "./RunInspector";
import { EditableRunTitle, runDisplayName } from "./RunTitle";
import {
  formatDuration,
  formatTimestamp,
  runStatusBadgeClasses,
} from "./RunList";

export type { RunViewMode };

function readSavedViewMode(runId: string): RunViewMode {
  try {
    const saved = window.sessionStorage.getItem(`plynx:runView:${runId}`);
    if (saved === "graph" || saved === "stepper") return saved;
  } catch {
    // Ignore storage access restrictions
  }
  return "stepper";
}

function writeSavedViewMode(runId: string, mode: RunViewMode): void {
  try {
    window.sessionStorage.setItem(`plynx:runView:${runId}`, mode);
  } catch {
    // Ignore storage access restrictions
  }
}

export function RunDetail({ runId }: { runId: string }) {
  const { navigate } = useRouter();
  const [runState, setRunState] = useState<RunState | null>(null);
  const [activeWorkflowDoc, setActiveWorkflowDoc] =
    useState<WorkflowDocument | null>(null);
  const [ops, setOps] = useState<Array<OpEntry>>([]);
  const [viewMode, setViewModeState] = useState<RunViewMode>(() =>
    readSavedViewMode(runId),
  );
  const [runLayoutMode, setRunLayoutMode] = useState<RunLayoutMode>("relayout");
  const [reloadSeq, setReloadSeq] = useState<number>(0);
  const [selectedNodeId, setSelectedNodeId] = useState<string | undefined>(
    undefined,
  );
  const [previewTarget, setPreviewTarget] =
    useState<ArtifactPreviewTarget | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionInProgress, setActionInProgress] = useState<boolean>(false);

  useEffect(() => {
    const previousTitle = document.title;
    return () => { document.title = previousTitle; };
  }, []);

  useEffect(() => {
    if (runState?.id === runId) document.title = `${runDisplayName(runState)} · PLynx`;
  }, [runId, runState]);

  const setViewMode = (mode: RunViewMode) => {
    setViewModeState(mode);
    writeSavedViewMode(runId, mode);
  };

  useEffect(() => {
    setSelectedNodeId(undefined);
    setViewModeState(readSavedViewMode(runId));
  }, [runId]);

  const opsMap = useMemo<Record<string, OpEntry>>(() => {
    const map: Record<string, OpEntry> = {};
    for (const op of ops) {
      map[op.id] = op;
    }
    return map;
  }, [ops]);

  useEffect(() => {
    let active = true;
    let unsubscribe: (() => void) | undefined;
    let snapshot: RunState;
    const triggerResync = snapshotRefresh(() => fetchRunState(runId), (latest) => {
      snapshot = latest;
      setRunState(latest);
    }, () => active);
    setLoading(true);
    setError(null);

    if (typeof fetchOps === "function") {
      fetchOps()
        .then((entries) => {
          if (active) setOps(entries);
        })
        .catch(() => {});
    }

    fetchRunState(runId)
      .then((initial) => {
        if (!active) return;
        snapshot = initial;
        setRunState(initial);
        setLoading(false);

        if (initial.workflow_path) {
          fetchWorkflow(initial.workflow_path)
            .then((doc) => {
              if (active) {
                setActiveWorkflowDoc(doc);
              }
            })
            .catch(() => {});
        }

        unsubscribe = subscribeRunEvents(
          runId,
          (event) => {
            if (!active) return;
            setRunState(prev => applyRunEvent(prev ?? createInitialRunState(runId), event));
            if (needsRunSnapshot(event, snapshot)) void triggerResync();
          },
          triggerResync,
          { follow: true, ...(initial.event_seq != null ? { after: initial.event_seq } : {}) },
        );
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof Error ? err.message : String(err));
          setLoading(false);
        }
      });

    return () => {
      active = false;
      unsubscribe?.();
    };
  }, [runId, reloadSeq]);

  const handleCancel = async () => {
    if (!runState) return;
    try {
      setActionInProgress(true);
      setActionError(null);
      await cancelRun(runState.id);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionInProgress(false);
    }
  };

  const handleResume = async () => {
    if (!runState) return;
    try {
      setActionInProgress(true);
      setActionError(null);
      const res = await resumeRun(runState.id);
      if (res.run_id !== runState.id) {
        navigate(`/runs/${res.run_id}`);
      } else {
        setReloadSeq((seq) => seq + 1);
      }
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionInProgress(false);
    }
  };

  const canCancel =
    runState &&
    (runState.status === "RUNNING" || runState.status === "WAITING_FOR_USER") &&
    !runState.cancel_requested;
  const canResume =
    runState &&
    (runState.status === "PENDING" ||
      runState.status === "FAILED" ||
      runState.status === "CANCELED" ||
      (runState.status === "WAITING_FOR_USER" && !runState.owner_pid));

  const runDiff = useMemo(
    () =>
      activeWorkflowDoc?.workflow && runState
        ? computeWorkflowRunDiff(activeWorkflowDoc.workflow, runState)
        : null,
    [activeWorkflowDoc, runState],
  );

  return (
    <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
      {/* Sub-header Control Panel Toolbar */}
      <ControlPanel label="Run actions">
        <div
          role="tablist"
          aria-label="Run view mode"
          className="control-toggle"
        >
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "stepper"}
            data-testid="view-toggle-stepper"
            onClick={() => setViewMode("stepper")}
            className={`control-button first ${
              viewMode === "stepper" ? "selected" : ""
            }`}
          >
            <FeatherIcon name="sliders" size={14} />
            <span className="control-button-text">Stepper</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "graph"}
            data-testid="view-toggle-graph"
            onClick={() => setViewMode("graph")}
            className={`control-button last ${
              viewMode === "graph" ? "selected" : ""
            }`}
          >
            <FeatherIcon name="grid" size={14} />
            <span className="control-button-text">Graph</span>
          </button>
        </div>

        <ControlSeparator />

        <ToolbarButton
          icon="list"
          text="All Runs"
          onClick={() => navigate("/runs")}
        />

        {runState?.workflow_path && (
          <ToolbarButton
            icon="edit-3"
            text="Edit Workflow"
            onClick={() => navigate(`/editor/${runState.workflow_path}`)}
          />
        )}

        {runState?.id === runId && <DuplicateRunButton key={runId} run={runState}
          onDuplicated={childId => navigate(`/runs/${childId}`)} />}
        {runState && viewMode === "graph" && <RunLayoutToggle mode={runLayoutMode} onChange={setRunLayoutMode} />}
        {runState?.id === runId && selectedNodeId && (
          <OperationReset run={runState} nodeId={selectedNodeId}
            onRunUpdated={updated => setRunState(prior => prior?.id === updated.id ? updated : prior)} />
        )}

        {canCancel && (
          <ToolbarButton
            icon="x"
            text="Cancel Run"
            variant="danger"
            available={!actionInProgress}
            onClick={() => void handleCancel()}
          />
        )}

        {canResume && (
          <ToolbarButton
            icon="rotate-ccw"
            text="Resume Run"
            variant="primary"
            available={!actionInProgress}
            onClick={() => void handleResume()}
          />
        )}

        {runState && (
          <div className="ml-auto flex min-w-0 flex-wrap items-center gap-3 pr-2 text-xs">
            {runState.parent_run_id && (
              <span>
                Duplicated from{" "}
                <Link
                  to={`/runs/${runState.parent_run_id}`}
                  className="underline hover:opacity-80"
                >
                  <code>{runState.parent_run_id}</code>
                </Link>
              </span>
            )}
            {runDiff?.hasChanges && (
              <span
                data-testid="run-hud-diff-indicator"
                className="node-diff-badge"
              >
                <FeatherIcon name="git-commit" size={10} />
                <span>Workflow modified since this run</span>
              </span>
            )}
            <EditableRunTitle
              key={runState.id}
              run={runState}
              onSaved={(updated) => setRunState((prior) =>
                prior?.id === updated.id ? { ...prior, title: updated.title } : prior)}
            />
            <span
              data-testid="run-status-badge"
              className={runStatusBadgeClasses(runState.status)}
            >
              {runState.status}
            </span>
            <span
              className="font-mono hidden md:inline"
              style={{ color: "var(--text-secondary)" }}
            >
              {formatDuration(runState.started_at, runState.finished_at)}
            </span>
            <span
              className="font-mono hidden lg:inline"
              style={{ color: "var(--text-tertiary)" }}
            >
              {formatTimestamp(runState.created_at)}
            </span>
          </div>
        )}
      </ControlPanel>

      {actionError && (
        <div
          role="alert"
          className="px-3 py-1.5 text-xs"
          style={{
            borderBottom: "1px solid var(--color-error)",
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
          }}
        >
          {actionError}
        </div>
      )}

      {runState?.error && (
        <div
          data-testid="run-error-banner"
          className="px-3 py-1.5 text-xs"
          style={{
            borderBottom: "1px solid var(--color-error)",
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
          }}
        >
          <span className="font-semibold">Error:</span> {runState.error}
        </div>
      )}

      {error ? (
        <div
          role="alert"
          className="m-3 rounded p-3 text-xs"
          style={{
            border: "1px solid var(--color-error)",
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
          }}
        >
          {error}
        </div>
      ) : loading && !runState ? (
        <div
          className="p-8 text-center text-sm"
          style={{ color: "var(--text-secondary)" }}
        >
          Loading run details...
        </div>
      ) : runState ? (
        <RunInspector
          runLayoutMode={runLayoutMode}
          runState={runState}
          viewMode={viewMode}
          ops={ops}
          opsMap={opsMap}
          editorWorkflow={activeWorkflowDoc?.workflow ?? null}
          fallbackLayout={activeWorkflowDoc?.layout ?? null}
          runDiff={runDiff}
          selectedNodeId={selectedNodeId}
          onSelectNode={setSelectedNodeId}
          onPreviewArtifact={setPreviewTarget}
          onApproved={() => setReloadSeq((s) => s + 1)}
          onCheckpointAnswered={() => setReloadSeq((s) => s + 1)}
          showLogsHeader={true}
        />
      ) : null}

      {previewTarget && (
        <ArtifactPreviewDialog
          title={previewTarget.title}
          url={previewTarget.url}
          filename={previewTarget.filename}
          mediaType={previewTarget.mediaType}
          sizeBytes={previewTarget.sizeBytes}
          outputKind={previewTarget.outputKind}
          onClose={() => setPreviewTarget(null)}
        />
      )}
    </div>
  );
}
