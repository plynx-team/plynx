import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchNodeAgentTurns,
  fetchNodeCombinedLogs,
  fetchNodeLogs,
  subscribeRunEvents,
} from "../api/client";
import type { AgentTurnModel, CombinedLogEntry } from "../api/types.gen";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { parseAnsi, stripAnsi } from "../utils/ansi";
import {
  DEFAULT_LOGS_HEIGHT,
  getMaxLogsHeight,
  LOGS_HEIGHT_STORAGE_KEY,
  MIN_LOGS_HEIGHT,
  useResizableSize,
} from "../utils/resizable";
import { ControlButton } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";

export type LogsDrawerTab = "all" | "stdout" | "stderr" | "agent_turns";

export interface LogsPanelProps {
  runId: string;
  nodeId: string;
  initialTab?: LogsDrawerTab;
  onClose?: () => void;
}

function formatTurnDuration(startedAt: number, finishedAt: number): string {
  const secs = Math.max(0, finishedAt - startedAt);
  if (secs < 1) {
    return `${Math.round(secs * 1000)}ms`;
  }
  return `${secs.toFixed(2)}s`;
}

function turnStatusStyle(status: AgentTurnModel["status"]): {
  borderColor: string;
  color: string;
} {
  if (status === "completed") {
    return {
      borderColor: "var(--color-status-success)",
      color: "var(--color-status-success)",
    };
  }
  if (status === "needs_input") {
    return {
      borderColor: "var(--color-warning)",
      color: "var(--color-warning)",
    };
  }
  return {
    borderColor: "var(--color-primary)",
    color: "var(--color-primary)",
  };
}

function formatCombinedEntryPlain(entry: CombinedLogEntry): string {
  if (entry.source === "attempt") {
    return entry.text;
  }
  return `[${entry.source}] ${stripAnsi(entry.text)}`;
}

function sourceBadgeMeta(entry: CombinedLogEntry): {
  label: string;
  style: { color: string; borderColor: string; backgroundColor: string };
} {
  if (entry.source === "stderr") {
    return {
      label: "stderr",
      style: {
        color: "var(--color-warning)",
        borderColor: "var(--border-warning)",
        backgroundColor: "var(--bg-warning-subtle)",
      },
    };
  }
  if (entry.source === "agent") {
    if (entry.status === "failed") {
      return {
        label: "Agent",
        style: {
          color: "var(--color-error)",
          borderColor: "var(--color-error)",
          backgroundColor: "var(--bg-error-subtle)",
        },
      };
    }
    return {
      label: "Agent",
      style: {
        color: "var(--color-primary)",
        borderColor: "var(--color-primary)",
        backgroundColor: "var(--color-primary-subtle)",
      },
    };
  }
  return {
    label: "stdout",
    style: {
      color: "var(--text-tertiary)",
      borderColor: "var(--border-subtle)",
      backgroundColor: "transparent",
    },
  };
}

function renderAnsiSegments(text: string) {
  const segments = parseAnsi(text);
  return segments.map((seg, sIdx) => (
    <span
      key={sIdx}
      className={`${seg.color ?? ""} ${seg.bold ? "font-bold" : ""} ${
        seg.dim ? "opacity-60" : ""
      } ${seg.underline ? "underline" : ""}`}
    >
      {seg.text}
    </span>
  ));
}

export function LogsPanel({ runId, nodeId, onClose, initialTab = "all" }: LogsPanelProps) {
  const [activeTab, setActiveTab] = useState<LogsDrawerTab>(initialTab);
  const [combinedEntries, setCombinedEntries] = useState<Array<CombinedLogEntry>>([]);
  const [combinedOrdered, setCombinedOrdered] = useState<boolean>(true);
  const [stdoutLines, setStdoutLines] = useState<Array<string>>([]);
  const [stderrLines, setStderrLines] = useState<Array<string>>([]);
  const [agentTurns, setAgentTurns] = useState<Array<AgentTurnModel>>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [autoScroll, setAutoScroll] = useState<boolean>(true);
  const [collapsed, setCollapsed] = useState<boolean>(false);
  const [filterQuery, setFilterQuery] = useState<string>("");
  const [copied, setCopied] = useState<boolean>(false);
  const logContainerRef = useRef<HTMLDivElement>(null);
  const {
    size: logsHeight,
    maxSize: maxLogsHeight,
    isDragging,
    onPointerDown,
    resetSize,
  } = useResizableSize({
    storageKey: LOGS_HEIGHT_STORAGE_KEY,
    defaultSize: DEFAULT_LOGS_HEIGHT,
    minSize: MIN_LOGS_HEIGHT,
    getMaxSize: getMaxLogsHeight,
    axis: "vertical",
    invert: true,
    disabled: collapsed,
  });

  const refreshAgentTurns = useCallback(
    async (isActiveCheck: () => boolean) => {
      if (typeof fetchNodeAgentTurns !== "function") return;
      try {
        const res = await fetchNodeAgentTurns(runId, nodeId);
        if (isActiveCheck() && Array.isArray(res?.turns)) {
          setAgentTurns(res.turns);
        }
      } catch {
        // Ignore missing/unmocked agent-turns endpoint
      }
    },
    [runId, nodeId],
  );

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setCombinedEntries([]);
    setCombinedOrdered(true);
    setStdoutLines([]);
    setStderrLines([]);
    setAgentTurns([]);

    void refreshAgentTurns(() => active);

    // The shared SSE connection can replay bytes already returned by REST.
    // Read from each cursor and coalesce events during an active read.
    function streamReader(stream: "stdout" | "stderr") {
      let offset = 0;
      let reading = false;
      let pending = false;
      const append = stream === "stdout" ? setStdoutLines : setStderrLines;
      return async () => {
        pending = true;
        if (reading) return;
        reading = true;
        try {
          while (active && pending) {
            pending = false;
            const chunk = await fetchNodeLogs(runId, nodeId, offset, stream);
            if (!active) return;
            offset = chunk.offset;
            if (chunk.lines.length) {
              append((previous) => [...previous, ...chunk.lines]);
            }
          }
        } catch (err) {
          if (active) setError(err instanceof Error ? err.message : String(err));
        } finally {
          reading = false;
        }
      };
    }

    function combinedReader() {
      let afterSeq = 0;
      let reading = false;
      let pending = false;
      return async () => {
        if (typeof fetchNodeCombinedLogs !== "function") return;
        pending = true;
        if (reading) return;
        reading = true;
        try {
          while (active && pending) {
            pending = false;
            const res = await fetchNodeCombinedLogs(runId, nodeId, afterSeq);
            if (!active || !res) return;
            setCombinedOrdered(res.ordered);
            if (res.next_seq > afterSeq) {
              afterSeq = res.next_seq;
            }
            if (Array.isArray(res.entries) && res.entries.length > 0) {
              setCombinedEntries((previous) => {
                const seen = new Set(previous.map((item) => item.seq));
                const fresh = res.entries.filter((item) => !seen.has(item.seq));
                return fresh.length > 0 ? [...previous, ...fresh] : previous;
              });
              if (res.entries.some((item) => item.source === "agent")) {
                void refreshAgentTurns(() => active);
              }
            }
          }
        } catch (err) {
          if (active) setError(err instanceof Error ? err.message : String(err));
        } finally {
          reading = false;
        }
      };
    }

    const readers = { stdout: streamReader("stdout"), stderr: streamReader("stderr") };
    const readCombined = combinedReader();
    const refreshLogs = () =>
      Promise.all([readCombined(), readers.stdout(), readers.stderr()]);
    const unsubscribe = subscribeRunEvents(
      runId,
      (event) => {
        if (event.type === "node_log" && event.data.node_id === nodeId) {
          if (event.data.stream === "stdout" || event.data.stream === "stderr") {
            void readers[event.data.stream]();
          }
          void readCombined();
        } else if (
          (event.type === "node_status" ||
            event.type === "node_checkpoint" ||
            event.type === "checkpoint_resolved") &&
          event.data.node_id === nodeId
        ) {
          void readCombined();
          void refreshAgentTurns(() => active);
        }
      },
      (event) => {
        if (event.type === "open") {
          void refreshLogs();
          void refreshAgentTurns(() => active);
        }
      },
    );
    void refreshLogs().then(() => {
      if (active) setLoading(false);
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [runId, nodeId, refreshAgentTurns]);

  const activeStreamLines = useMemo(() => {
    if (activeTab === "stdout") return stdoutLines;
    if (activeTab === "stderr") return stderrLines;
    return [];
  }, [activeTab, stdoutLines, stderrLines]);

  useEffect(() => {
    if (
      activeTab !== "agent_turns" &&
      autoScroll &&
      !collapsed &&
      logContainerRef.current
    ) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [combinedEntries, activeStreamLines, activeTab, autoScroll, collapsed]);

  const handleSelectTab = (tab: LogsDrawerTab) => {
    setActiveTab(tab);
    if (collapsed) {
      setCollapsed(false);
    }
    if (tab === "agent_turns") {
      let mounted = true;
      void refreshAgentTurns(() => mounted);
      return () => {
        mounted = false;
      };
    }
    return undefined;
  };

  const getExportContent = () => {
    if (activeTab === "agent_turns") {
      return JSON.stringify({ schema: 1, turns: agentTurns }, null, 2);
    }
    if (activeTab === "all") {
      return combinedEntries.map(formatCombinedEntryPlain).join("\n");
    }
    return stripAnsi(activeStreamLines.join("\n"));
  };

  const handleDownload = () => {
    const rawContent = getExportContent();
    const mime =
      activeTab === "agent_turns"
        ? "application/json;charset=utf-8"
        : "text/plain;charset=utf-8";
    const ext = activeTab === "agent_turns" ? "agent_turns.json" : "log";
    const blob = new Blob([rawContent], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${runId.slice(0, 8)}-${nodeId}.${ext}`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const handleCopy = async () => {
    const rawContent = getExportContent();
    try {
      await navigator.clipboard.writeText(rawContent);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Ignore clipboard write failure
    }
  };

  const allIndexedLines = useMemo(
    () => activeStreamLines.map((line, idx) => ({ line, originalIndex: idx + 1 })),
    [activeStreamLines],
  );

  const filteredLines = useMemo(() => {
    if (!filterQuery.trim()) return allIndexedLines;
    const q = filterQuery.toLowerCase();
    return allIndexedLines.filter(({ line }) =>
      stripAnsi(line).toLowerCase().includes(q),
    );
  }, [allIndexedLines, filterQuery]);

  const filteredCombinedEntries = useMemo(() => {
    if (!filterQuery.trim()) return combinedEntries;
    const q = filterQuery.toLowerCase();
    return combinedEntries.filter((entry) =>
      stripAnsi(entry.text).toLowerCase().includes(q),
    );
  }, [combinedEntries, filterQuery]);

  return (
    <div data-testid="logs-panel" className="logs-drawer">
      {!collapsed && (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize logs panel"
          aria-valuenow={logsHeight}
          aria-valuemin={MIN_LOGS_HEIGHT}
          aria-valuemax={maxLogsHeight}
          data-testid="logs-resize-handle"
          className={`pane-resize-handle-horizontal ${isDragging ? "is-dragging" : ""}`.trim()}
          onPointerDown={onPointerDown}
          onDoubleClick={resetSize}
        />
      )}
      {/* Drawer Header */}
      <div className="logs-drawer-header">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            className="flex items-center gap-1.5 text-xs font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            <FeatherIcon
              name={collapsed ? "chevron-up" : "chevron-down"}
              size={14}
            />
            <FeatherIcon
              name="terminal"
              size={13}
              style={{ color: "var(--color-primary)" }}
            />
            <span className="font-mono">
              Logs:{" "}
              <span style={{ color: "var(--color-primary)" }}>{nodeId}</span>
            </span>
          </button>
          <span
            className="text-[11px] font-mono"
            style={{ color: "var(--text-tertiary)" }}
          >
            ({combinedEntries.length} lines)
          </span>

          {/* Stream & Agent Turns Tabs */}
          <div
            role="tablist"
            aria-label="Log streams"
            className="flex items-center gap-1 ml-1"
          >
            {(
              [
                { id: "all", label: "All" },
                { id: "stdout", label: "stdout" },
                { id: "stderr", label: "stderr" },
                {
                  id: "agent_turns",
                  label:
                    agentTurns.length > 0
                      ? `Agent Turns (${agentTurns.length})`
                      : "Agent Turns",
                },
              ] as const
            ).map((tab) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  data-testid={`logs-tab-${tab.id}`}
                  onClick={() => handleSelectTab(tab.id)}
                  className="px-2 py-0.5 rounded text-[11px] font-mono border transition-colors"
                  style={{
                    borderColor: selected
                      ? "var(--color-primary)"
                      : "var(--border-subtle)",
                    backgroundColor: selected
                      ? "var(--color-primary-subtle)"
                      : "transparent",
                    color: selected
                      ? "var(--text-primary)"
                      : "var(--text-secondary)",
                  }}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {activeTab !== "agent_turns" && (
            <>
              <input
                type="text"
                placeholder="Filter logs..."
                value={filterQuery}
                onChange={(e) => setFilterQuery(e.target.value)}
                className="h-6 px-2 text-xs"
              />

              <label
                className="flex items-center gap-1 text-xs cursor-pointer"
                style={{ color: "var(--text-secondary)" }}
              >
                <input
                  type="checkbox"
                  checked={autoScroll}
                  onChange={(e) => setAutoScroll(e.target.checked)}
                  className="h-3.5 w-3.5"
                />
                <span>Auto-scroll</span>
              </label>
            </>
          )}

          <ControlButton
            icon="copy"
            text={copied ? "Copied!" : "Copy"}
            onClick={handleCopy}
            className="!h-6 !min-h-6 !px-2 !text-xs"
          />

          <ControlButton
            icon="download"
            text="Download"
            onClick={handleDownload}
            className="!h-6 !min-h-6 !px-2 !text-xs"
          />

          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close logs"
              className="p-1"
              style={{ color: "var(--text-secondary)" }}
            >
              <FeatherIcon name="x" size={14} />
            </button>
          )}
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div
          role="alert"
          className="px-3 py-1.5 text-xs"
          style={{
            borderBottom: "1px solid var(--color-error)",
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
          }}
        >
          {error}
        </div>
      )}

      {/* Drawer Content Area */}
      {!collapsed && (
        <div
          ref={logContainerRef}
          data-testid="logs-body"
          className="overflow-y-auto p-2.5 font-mono text-xs leading-relaxed"
          style={{
            height: `${logsHeight}px`,
            backgroundColor: "var(--bg-app)",
            color: "var(--text-primary)",
          }}
        >
          {activeTab === "agent_turns" ? (
            agentTurns.length === 0 ? (
              <p
                data-testid="agent-turns-empty"
                style={{ color: "var(--text-tertiary)" }}
              >
                No agent turns recorded for this node.
              </p>
            ) : (
              <div
                data-testid="agent-turns-list"
                className="space-y-2 font-sans"
              >
                {agentTurns.map((turn) => {
                  const badge = turnStatusStyle(turn.status);
                  return (
                    <div
                      key={turn.turn_index}
                      data-testid={`agent-turn-card-${turn.turn_index}`}
                      className="rounded p-2 space-y-1.5"
                      style={{
                        backgroundColor: "var(--bg-panel)",
                        border: "1px solid var(--border-subtle)",
                      }}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-mono font-semibold">
                            Turn #{turn.turn_index}
                          </span>
                          <span
                            className="px-1.5 py-0.5 rounded font-mono text-[10px] border"
                            style={{
                              borderColor: "var(--border-subtle)",
                              color: "var(--text-secondary)",
                            }}
                          >
                            {turn.provider}
                            {turn.model ? ` · ${turn.model}` : ""}
                          </span>
                          <span
                            data-testid={`agent-turn-status-${turn.turn_index}`}
                            className="px-1.5 py-0.5 rounded font-mono text-[10px] border uppercase"
                            style={badge}
                          >
                            {turn.status}
                          </span>
                        </div>
                        <div
                          className="flex items-center gap-2 text-[11px] font-mono"
                          style={{ color: "var(--text-tertiary)" }}
                        >
                          {turn.session_id && (
                            <span title="Session ID">
                              session: {turn.session_id}
                            </span>
                          )}
                          <span>
                            {formatTurnDuration(
                              turn.started_at,
                              turn.finished_at,
                            )}
                          </span>
                        </div>
                      </div>

                      {turn.prompt_summary && (
                        <div
                          className="text-xs"
                          style={{ color: "var(--text-secondary)" }}
                        >
                          {turn.prompt_summary}
                        </div>
                      )}

                      {turn.questions && turn.questions.length > 0 && (
                        <div
                          className="rounded p-1.5 space-y-1 text-xs"
                          style={{
                            backgroundColor: "var(--bg-app)",
                            border: "1px solid var(--border-subtle)",
                          }}
                        >
                          <div
                            className="text-[10px] font-semibold uppercase"
                            style={{ color: "var(--text-tertiary)" }}
                          >
                            Questions Asked
                          </div>
                          {turn.questions.map((q) => {
                            const ans = turn.user_answers?.[q.id];
                            return (
                              <div key={q.id} className="space-y-0.5">
                                <div>
                                  <span className="font-mono font-semibold">
                                    {q.id}:
                                  </span>{" "}
                                  <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{q.question}</span>
                                </div>
                                {ans !== undefined && (
                                  <div
                                    className="font-mono text-[11px] pl-2 whitespace-pre-wrap [overflow-wrap:anywhere]"
                                    style={{ color: "var(--color-primary)" }}
                                  >
                                    Answer:{" "}
                                    {Array.isArray(ans)
                                      ? ans.join(", ")
                                      : ans}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}

                      {turn.graph_patch && (
                        <div
                          className="rounded p-1.5 space-y-1 text-xs [overflow-wrap:anywhere]"
                          style={{
                            backgroundColor: "var(--bg-app)",
                            border: "1px solid var(--border-subtle)",
                          }}
                        >
                          <div className="font-semibold">Proposed Patch</div>
                          <MarkdownPreviewer
                            content={turn.graph_patch.reason}
                            allowLinks={false}
                          />
                          <details>
                            <summary className="cursor-pointer font-semibold">
                              Patch details (JSON)
                            </summary>
                            <pre className="mt-1 font-mono text-[11px] whitespace-pre-wrap overflow-x-auto">
                              {JSON.stringify(
                                {
                                  add_nodes: turn.graph_patch.add_nodes,
                                  rewire_inputs: turn.graph_patch.rewire_inputs,
                                  retarget_stage_outputs: turn.graph_patch.retarget_stage_outputs,
                                },
                                null,
                                2,
                              )}
                            </pre>
                          </details>
                        </div>
                      )}

                      {turn.outputs && (
                        <pre
                          className="rounded p-1.5 font-mono text-[11px] whitespace-pre-wrap overflow-x-auto"
                          style={{
                            backgroundColor: "var(--bg-app)",
                            border: "1px solid var(--border-subtle)",
                          }}
                        >
                          {JSON.stringify(turn.outputs, null, 2)}
                        </pre>
                      )}
                    </div>
                  );
                })}
              </div>
            )
          ) : loading ? (
            <p style={{ color: "var(--text-tertiary)" }}>
              Loading log output...
            </p>
          ) : activeTab === "all" ? (
            <>
              {!combinedOrdered && (
                <div
                  data-testid="logs-legacy-order-notice"
                  className="mb-2 rounded border px-2 py-1 font-sans text-[11px]"
                  style={{
                    borderColor: "var(--border-subtle)",
                    backgroundColor: "var(--bg-panel)",
                    color: "var(--text-secondary)",
                  }}
                >
                  Cross-stream log order was not recorded for this legacy run (showing stdout then stderr).
                </div>
              )}
              {filteredCombinedEntries.length === 0 ? (
                <p style={{ color: "var(--text-tertiary)" }}>
                  {combinedEntries.length === 0
                    ? "No logs recorded for this node yet."
                    : "No lines match the current filter."}
                </p>
              ) : (
                <div className="space-y-0.5">
                  {filteredCombinedEntries.map((entry) => {
                    if (entry.source === "attempt") {
                      return (
                        <div
                          key={entry.seq}
                          data-testid={`log-entry-${entry.seq}`}
                          data-log-source="attempt"
                          className="flex items-center gap-2 py-1 my-1 text-[10px] select-none"
                          style={{ color: "var(--text-tertiary)" }}
                        >
                          <span
                            className="flex-1 border-t"
                            style={{ borderColor: "var(--border-subtle)" }}
                          />
                          <span className="font-mono">{entry.text}</span>
                          <span
                            className="flex-1 border-t"
                            style={{ borderColor: "var(--border-subtle)" }}
                          />
                        </div>
                      );
                    }

                    const badge = sourceBadgeMeta(entry);
                    if (entry.source === "agent") {
                      return (
                        <button
                          key={entry.seq}
                          type="button"
                          data-testid={`log-entry-${entry.seq}`}
                          data-log-source="agent"
                          title="Open Agent Turns"
                          onClick={() => handleSelectTab("agent_turns")}
                          className="w-full text-left flex items-start gap-2 px-1 py-0.5 rounded hover:bg-[var(--bg-card-hover)] cursor-pointer"
                        >
                          <span
                            className="w-7 shrink-0 text-right text-[10px] select-none pt-0.5"
                            style={{ color: "var(--text-tertiary)" }}
                          >
                            {entry.seq}
                          </span>
                          <span
                            className="w-12 shrink-0 text-center rounded border px-1 py-px text-[10px] font-mono select-none"
                            style={badge.style}
                          >
                            {badge.label}
                          </span>
                          <span
                            className="flex-1 whitespace-pre-wrap break-all"
                            style={{
                              color:
                                entry.status === "failed"
                                  ? "var(--color-error)"
                                  : "var(--text-primary)",
                            }}
                          >
                            {entry.text}
                          </span>
                          <FeatherIcon
                            name="chevron-right"
                            size={12}
                            className="shrink-0 mt-0.5"
                            style={{ color: "var(--text-tertiary)" }}
                          />
                        </button>
                      );
                    }

                    return (
                      <div
                        key={entry.seq}
                        data-testid={`log-entry-${entry.seq}`}
                        data-log-source={entry.source}
                        className="flex items-start gap-2 px-1 hover:bg-[var(--bg-card-hover)]"
                      >
                        <span
                          className="w-7 shrink-0 text-right text-[10px] select-none pt-0.5"
                          style={{ color: "var(--text-tertiary)" }}
                        >
                          {entry.seq}
                        </span>
                        <span
                          className="w-12 shrink-0 text-center rounded border px-1 py-px text-[10px] font-mono select-none"
                          style={badge.style}
                        >
                          {badge.label}
                        </span>
                        <div className="flex-1 whitespace-pre-wrap break-all">
                          {renderAnsiSegments(entry.text)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          ) : filteredLines.length === 0 ? (
            <p style={{ color: "var(--text-tertiary)" }}>
              {activeStreamLines.length === 0
                ? "No logs recorded for this node yet."
                : "No lines match the current filter."}
            </p>
          ) : (
            <div className="space-y-0.5">
              {filteredLines.map(({ line, originalIndex }) => (
                <div
                  key={originalIndex}
                  className="flex items-start gap-2.5 px-1 hover:bg-[var(--bg-card-hover)]"
                >
                  <span
                    className="w-7 shrink-0 text-right text-[10px] select-none"
                    style={{ color: "var(--text-tertiary)" }}
                  >
                    {originalIndex}
                  </span>
                  <div className="flex-1 whitespace-pre-wrap break-all">
                    {renderAnsiSegments(line)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
