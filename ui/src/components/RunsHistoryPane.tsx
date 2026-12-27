import { useState } from "react";
import type { RunState, RunStatus, RunSummary } from "../api/types.gen";
import { FeatherIcon, type FeatherIconName } from "./FeatherIcon";
import { formatTimestamp } from "./RunList";
import { RunHistoryRow } from "./RunHistoryRow";
import { EditableRunTitle, RunTitle } from "./RunTitle";

export interface RunsHistoryPaneProps {
  runs: ReadonlyArray<RunSummary>;
  selectedRunId: string | null;
  onSelectRun: (runId: string | null) => void;
  onRunUpdated?: (run: RunState) => void;
  onRunDuplicated?: (runId: string) => Promise<void>;
  onRunRenamed?: (run: RunState) => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  compactLimit?: number;
  pageSize?: number;
  hasUnsavedChanges?: boolean;
  fullHeight?: boolean;
  hasMore?: boolean;
  loadingMore?: boolean;
  onLoadMore?: () => void;
}

function getRunStatusIcon(status: RunStatus): {
  icon: FeatherIconName;
  color: string;
  spin?: boolean;
} {
  switch (status) {
    case "PENDING":
      return { icon: "clock", color: "var(--color-status-pending)" };
    case "RUNNING":
      return { icon: "loader", color: "var(--color-status-running)", spin: true };
    case "WAITING_FOR_USER":
      return { icon: "help-circle", color: "var(--color-status-in-queue)" };
    case "SUCCESS":
      return { icon: "check-circle", color: "var(--color-status-success)" };
    case "FAILED":
      return { icon: "alert-circle", color: "var(--color-status-failed)" };
    case "CANCELED":
      return { icon: "slash", color: "var(--color-status-canceled)" };
  }
}

export function RunsHistoryPane({
  runs,
  selectedRunId,
  onSelectRun,
  onRunRenamed,
  onRunUpdated,
  onRunDuplicated,
  collapsed = false,
  onToggleCollapse,
  compactLimit = 2,
  pageSize = 10,
  hasUnsavedChanges = false,
  fullHeight = false,
  hasMore = false,
  loadingMore = false,
  onLoadMore,
}: RunsHistoryPaneProps) {
  const [pageSelection, setPageSelection] = useState<{ runId: string | null; page: number }>();
  const [showAllInEditMode, setShowAllInEditMode] = useState<boolean>(false);

  const isInspectingRun = selectedRunId !== null;
  const isExpandedList = isInspectingRun || showAllInEditMode || fullHeight;

  const selectedIndex = selectedRunId ? runs.findIndex(run => run.id === selectedRunId) : -1;
  const page = pageSelection?.runId === selectedRunId
    ? pageSelection.page : Math.floor(Math.max(0, selectedIndex) / pageSize);
  const setPage = (nextPage: number) => setPageSelection({ runId: selectedRunId, page: nextPage });

  const totalPages = Math.max(1, Math.ceil(runs.length / pageSize));
  const safePage = Math.min(page, totalPages - 1);

  const visibleRuns = isExpandedList
    ? runs.slice(safePage * pageSize, (safePage + 1) * pageSize)
    : runs.slice(0, compactLimit);

  const activeRunningCount = runs.filter((r) => r.status === "RUNNING").length;

  return (
    <section
      data-testid="runs-history-pane"
      className={`dock-accordion-section ${
        collapsed
          ? "is-collapsed"
          : isInspectingRun || fullHeight || showAllInEditMode
          ? "is-expanded-full"
          : "is-compact"
      }`}
    >
      <button
        type="button"
        data-testid="runs-accordion-toggle"
        onClick={onToggleCollapse}
        className="dock-accordion-header"
      >
        <span className="flex items-center gap-1.5 truncate">
          <FeatherIcon
            name={collapsed ? "chevron-right" : "chevron-down"}
            size={13}
          />
          <FeatherIcon
            name="activity"
            size={13}
            style={{
              color:
                activeRunningCount > 0 ? "var(--color-status-running)" : "var(--color-primary)",
            }}
          />
          <span className="truncate">Runs &amp; Mode</span>
        </span>
        <span className="flex items-center gap-1.5">
          {activeRunningCount > 0 && (
            <span
              data-testid="runs-active-indicator"
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold"
              style={{
                backgroundColor: "var(--bg-info-subtle)",
                color: "var(--color-status-running)",
              }}
            >
              <FeatherIcon name="loader" size={10} className="animate-spin" />
              {activeRunningCount}
            </span>
          )}
          <span
            className="font-mono text-[11px]"
            style={{ color: "var(--text-tertiary)" }}
          >
            {runs.length}
          </span>
        </span>
      </button>

      {!collapsed && (
        <div className="dock-accordion-body">
          {/* Pinned Working Draft (Clean Blueprint Editor Mode) */}
          <button
            type="button"
            data-testid="mode-working-draft"
            onClick={() => onSelectRun(null)}
            className={`run-history-item working-draft ${
              selectedRunId === null ? "selected" : ""
            }`}
          >
            <div className="flex items-center justify-between gap-1.5 w-full">
              <span className="flex items-center gap-1.5 font-semibold text-xs truncate">
                <FeatherIcon
                  name="edit-3"
                  size={13}
                  style={{
                    color:
                      selectedRunId === null
                        ? "var(--color-primary)"
                        : "var(--text-secondary)",
                  }}
                />
                <span className="truncate">Working Draft</span>
              </span>
              <span
                className="rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide"
                style={{
                  backgroundColor:
                    selectedRunId === null
                      ? "var(--color-primary)"
                      : "var(--bg-panel)",
                  color:
                    selectedRunId === null ? "var(--text-on-primary)" : "var(--text-secondary)",
                }}
              >
                {selectedRunId === null ? "Editing" : "Edit"}
              </span>
            </div>
            <div
              className="flex items-center justify-between text-[11px] w-full"
              style={{ color: "var(--text-tertiary)" }}
            >
              <span>
                {selectedRunId === null
                  ? "Clean blueprint mode"
                  : "Click to return to editor"}
              </span>
              {hasUnsavedChanges && (
                <span style={{ color: "var(--color-warning)" }}>● Unsaved</span>
              )}
            </div>
          </button>

          {/* Runs List */}
          <div
            data-testid="runs-history-list"
            className="runs-history-list space-y-1"
          >
            {runs.length === 0 ? (
              <div
                className="px-2 py-2.5 text-center text-[11px]"
                style={{ color: "var(--text-tertiary)" }}
              >
                No runs yet. Click <strong>Run Workflow</strong> to execute.
              </div>
            ) : (
              visibleRuns.map((run) => {
                const isSelected = selectedRunId === run.id;
                const statusMeta = getRunStatusIcon(run.status);
                const itemTooltip = run.title?.trim()
                  ? `${run.title.trim()} (${run.id} · ${run.status})`
                  : `${run.id} (${run.status})`;
                const card = (
                  <div
                    role="button"
                    tabIndex={0}
                    data-testid={`run-history-item-${run.id}`}
                    onClick={() => onSelectRun(isSelected ? null : run.id)}
                    onKeyDown={(event) => {
                      if (
                        event.target === event.currentTarget &&
                        (event.key === "Enter" || event.key === " ")
                      ) {
                        event.preventDefault();
                        onSelectRun(isSelected ? null : run.id);
                      }
                    }}
                    className={`run-history-item ${
                      isSelected ? "selected" : ""
                    } ${run.status === "RUNNING" ? "is-running" : ""}`}
                    title={itemTooltip}
                  >
                    <div className="flex items-center gap-1.5 w-full min-w-0 text-xs">
                      <FeatherIcon
                        name={statusMeta.icon}
                        size={12}
                        className={statusMeta.spin ? "shrink-0 animate-spin" : "shrink-0"}
                        style={{ color: statusMeta.color }}
                      />
                      {isSelected && onRunRenamed ? (
                        <EditableRunTitle
                          key={run.id}
                          run={run}
                          onSaved={onRunRenamed}
                          fullWidth
                          iconSize={12}
                        />
                      ) : (
                        <div className="flex min-w-0 flex-1 items-center">
                          <RunTitle run={run} />
                        </div>
                      )}
                    </div>
                    <div
                      className="flex items-center text-[11px] w-full"
                      style={{ color: "var(--text-tertiary)" }}
                    >
                      <span>{formatTimestamp(run.created_at)}</span>
                    </div>
                  </div>
                );
                return onRunUpdated && onRunDuplicated ? (
                  <RunHistoryRow key={run.id} run={run} onUpdated={onRunUpdated}
                    className="flex min-w-0 items-center gap-1"
                    onDuplicated={async childId => {
                      await onRunDuplicated(childId);
                      setPage(0);
                    }}>
                    {card}
                  </RunHistoryRow>
                ) : <div key={run.id}>{card}</div>;
              })
            )}
          </div>

          {/* Footer: either "Show all N runs" in compact mode, or Paginator in expanded mode */}
          {!isExpandedList && runs.length > compactLimit && (
            <button
              type="button"
              data-testid="runs-show-all-btn"
              onClick={() => setShowAllInEditMode(true)}
              className="w-full py-1 text-center text-[11px] rounded hover:bg-[var(--bg-button-hover)]"
              style={{ color: "var(--color-primary)" }}
            >
              Show all {runs.length} runs…
            </button>
          )}

          {isExpandedList && runs.length > pageSize && (
            <div
              data-testid="runs-paginator"
              className="flex items-center justify-between pt-1 px-1 text-[11px]"
              style={{
                borderTop: "1px solid var(--border-subtle)",
                color: "var(--text-secondary)",
              }}
            >
              <button
                type="button"
                data-testid="runs-page-prev"
                disabled={safePage === 0}
                onClick={() => setPage(safePage - 1)}
                className="px-1.5 py-0.5 rounded disabled:opacity-40 hover:bg-[var(--bg-button-hover)]"
              >
                &lsaquo; Prev
              </button>
              <span data-testid="runs-page-indicator" className="font-mono">
                {safePage + 1} / {totalPages}
              </span>
              <button
                type="button"
                data-testid="runs-page-next"
                disabled={safePage >= totalPages - 1}
                onClick={() => setPage(safePage + 1)}
                className="px-1.5 py-0.5 rounded disabled:opacity-40 hover:bg-[var(--bg-button-hover)]"
              >
                Next &rsaquo;
              </button>
            </div>
          )}

          {showAllInEditMode && !isInspectingRun && !fullHeight && runs.length > compactLimit && (
            <button
              type="button"
              onClick={() => setShowAllInEditMode(false)}
              className="w-full py-0.5 text-center text-[10px] hover:underline"
              style={{ color: "var(--text-tertiary)" }}
            >
              Show fewer
            </button>
          )}

          {hasMore && onLoadMore && (
            <button
              type="button"
              data-testid="runs-load-more-btn"
              disabled={loadingMore}
              onClick={onLoadMore}
              className="w-full py-1 text-center text-[11px] rounded hover:bg-[var(--bg-button-hover)] disabled:opacity-40"
              style={{ color: "var(--color-primary)" }}
            >
              {loadingMore ? "Loading older runs…" : "Load older runs…"}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
