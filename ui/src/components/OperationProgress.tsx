import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import type { NodeRunState } from "../api/types.gen";
import { FeatherIcon } from "./FeatherIcon";

/** Age of the last update, in seconds, after which the bar says how old it is. */
const STALE_AFTER = 60;

const ProgressClockContext = createContext(0);
const nowSeconds = () => Date.now() / 1000;

/** The one timer of a view. It ticks only while a running operation reports progress. */
export function ProgressClock({ nodes, children }: { nodes?: Record<string, NodeRunState>; children: ReactNode }) {
  const active = Object.values(nodes ?? {}).some(node => node.status === "RUNNING" && node.progress);
  const [now, setNow] = useState(nowSeconds);
  useEffect(() => {
    if (!active) return;
    setNow(nowSeconds());
    const timer = window.setInterval(() => setNow(nowSeconds()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  return <ProgressClockContext.Provider value={now}>{children}</ProgressClockContext.Provider>;
}

function duration(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  if (whole < 60) return `${whole}s`;
  if (whole < 3600) return `${Math.floor(whole / 60)}m`;
  return `${Math.floor(whole / 3600)}h ${Math.floor((whole % 3600) / 60)}m`;
}

const count = (value: number) => String(Number(value.toFixed(2)));

/**
 * The progress bar of one operation, on a Graph card or a Stepper row. A failed or canceled
 * operation without a bar shows the count of its saved items.
 * It renders only inline elements, because a Stepper row can be a button.
 */
export function OperationProgress({ nodeState, variant }: {
  nodeState?: NodeRunState;
  variant: "graph" | "stepper";
}) {
  const now = useContext(ProgressClockContext);
  const progress = nodeState?.progress;
  const status = nodeState?.status;
  const running = status === "RUNNING";
  const stopped = status === "FAILED" || status === "CANCELED";
  if (nodeState?.cache_hit || !(running || stopped)) return null;
  const className = `op-progress ${variant}${status === "FAILED" ? " failed" : ""}`;
  if (!progress) {
    const saved = nodeState?.saved_items;
    if (!stopped || !saved) return null;
    return (
      <span className={className}>
        <span className="op-progress-text">
          <span>{saved.total == null ? `${saved.done} done` : `${saved.done} of ${saved.total} done`}</span>
        </span>
      </span>
    );
  }

  const { n, total, unit, desc, postfix } = progress;
  const known = total != null;
  const fraction = known && total > 0 ? Math.min(1, Math.max(0, n / total)) : 0;
  const counted = known ? `${count(n)}/${count(total)}` : `${count(n)} ${unit}`;
  const age = now - progress.updated_at;
  const aria = {
    role: "progressbar",
    "aria-label": desc || "Progress",
    "aria-valuetext": postfix ? `${counted}, ${postfix}` : counted,
    ...(known ? { "aria-valuemin": 0, "aria-valuemax": total, "aria-valuenow": Math.min(total, Math.max(0, n)) } : {}),
  };
  const track = known && (
    <span {...aria} className="op-progress-track">
      <span className="op-progress-fill" style={{ width: `${fraction * 100}%` }} />
    </span>
  );

  return (
    <span className={className}>
      {variant === "stepper" && track}
      <span className="op-progress-text">
        {/* A Graph card already has a spinner in its header. */}
        {!known && running && variant === "stepper" && (
          <span {...aria} className="inline-flex text-[var(--color-status-running)]">
            <FeatherIcon name="loader" size={11} className="motion-safe:animate-spin" />
          </span>
        )}
        {!known && !(running && variant === "stepper") && <span {...aria} className="sr-only" />}
        {desc && <span className="truncate" title={desc}>{desc}</span>}
        <span className="shrink-0">{running ? counted : `Stopped at ${counted}`}</span>
        {postfix && <span className="truncate" title={postfix}>{postfix}</span>}
        {running && known && variant === "graph" && <span className="shrink-0">{Math.floor(fraction * 100)}%</span>}
        {running && (!known || variant === "stepper") && (
          <span className="shrink-0">{duration(now - progress.started_at)} elapsed</span>
        )}
        {running && age > STALE_AFTER && <span className="shrink-0">last update {duration(age)} ago</span>}
      </span>
      {variant === "graph" && track}
    </span>
  );
}
