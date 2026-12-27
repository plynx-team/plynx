import { useEffect, type Dispatch, type SetStateAction } from "react";
import { fetchRunState, subscribeRunEvents } from "../api/client";
import { snapshotRefresh } from "../api/runSnapshot";
import type { RunSummary } from "../api/types.gen";

export function useLiveRunSummaries(
  runs: ReadonlyArray<RunSummary>,
  setRuns: Dispatch<SetStateAction<ReadonlyArray<RunSummary>>>,
  excludedId?: string | null,
) {
  // The editor can also have inspection and log streams on this origin.
  const liveRunIds = runs
    .filter(run => run.id !== excludedId && ["PENDING", "RUNNING", "WAITING_FOR_USER"].includes(run.status))
    .slice(0, excludedId === undefined ? 4 : 2)
    .map((run) => run.id)
    .join(",");
  useEffect(() => {
    if (!liveRunIds) return;
    let active = true;
    const subscriptions: Array<() => void> = [];
    for (const id of liveRunIds.split(",")) {
      void fetchRunState(id).then((snapshot) => {
        if (!active || snapshot.id !== id) return;
        setRuns((prev) => prev.map((run) => run.id === id ? {
          ...run,
          title: snapshot.title,
          cancel_requested: snapshot.cancel_requested,
          status: snapshot.status,
          started_at: snapshot.started_at,
          finished_at: snapshot.finished_at,
        } : run));
        if (["SUCCESS", "FAILED", "CANCELED"].includes(snapshot.status)) return;
        const refresh = snapshotRefresh(() => fetchRunState(id), latest =>
          setRuns(prev => prev.map(run => run.id === id ? {
            ...run, status: latest.status, title: latest.title, cancel_requested: latest.cancel_requested,
            started_at: latest.started_at, finished_at: latest.finished_at,
          } : run)), () => active);
        subscriptions.push(subscribeRunEvents(id, (event) => {
          if (event.type !== "run_status") return;
          const finished = ["SUCCESS", "FAILED", "CANCELED"].includes(event.data.status);
          setRuns((prev) => prev.map((run) => run.id === id ? {
            ...run,
            status: event.data.status,
            title: event.data.title === undefined ? run.title : event.data.title,
            finished_at: finished ? event.ts : run.finished_at,
          } : run));
        }, refresh, { follow: true, after: snapshot.event_seq ?? undefined }));
      }).catch(() => {});
    }
    return () => {
      active = false;
      subscriptions.forEach((unsubscribe) => unsubscribe());
    };
  }, [liveRunIds, setRuns]);
}
