import { describe, expect, it } from "vitest";
import {
  applyRunEvent,
  createInitialRunState,
  keepNewerProgress,
  reduceRunEvents,
} from "./reducer";
import { needsRunSnapshot, snapshotRefresh } from "./runSnapshot";
import type { NodeProgress, RunEvent, RunState } from "./types.gen";

const RECORDED_FOO_OR_WOO_EVENTS: ReadonlyArray<RunEvent> = [
  {
    seq: 1,
    ts: 1731800000.0,
    type: "run_status",
    data: { run_id: "20261116_201500_a1b2c3", status: "RUNNING" },
  },
  {
    seq: 2,
    ts: 1731800000.1,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      status: "PENDING",
      cache_hit: false,
      attempt: 0,
    warnings: [],
    },
  },
  {
    seq: 3,
    ts: 1731800000.1,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "echo",
      status: "PENDING",
      cache_hit: false,
      attempt: 0,
    warnings: [],
    },
  },
  {
    seq: 4,
    ts: 1731800000.2,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      status: "RUNNING",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
  },
  {
    seq: 5,
    ts: 1731800000.3,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      status: "WAITING_FOR_USER",
      cache_hit: false,
      attempt: 1,
      warnings: [],
      exit_code: 10,
    },
  },
  {
    seq: 6,
    ts: 1731800000.3,
    type: "node_checkpoint",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      checkpoint_id: "cp_0",
      question: "foo or woo?",
      options: ["foo", "woo"],
      allow_freeform: false,
      questions: [],
    },
  },
  {
    seq: 7,
    ts: 1731800000.4,
    type: "checkpoint_resolved",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      checkpoint_id: "cp_0",
    },
  },
  {
    seq: 8,
    ts: 1731800000.5,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      status: "RUNNING",
      cache_hit: false,
      attempt: 2,
    warnings: [],
    },
  },
  {
    seq: 9,
    ts: 1731800000.6,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "pick",
      status: "SUCCESS",
      cache_hit: false,
      attempt: 2,
      warnings: [],
      exit_code: 0,
    },
  },
  {
    seq: 10,
    ts: 1731800000.7,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "echo",
      status: "RUNNING",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
  },
  {
    seq: 11,
    ts: 1731800000.8,
    type: "node_status",
    data: {
      run_id: "20261116_201500_a1b2c3",
      node_id: "echo",
      status: "SUCCESS",
      cache_hit: false,
      attempt: 1,
      warnings: [],
      exit_code: 0,
    },
  },
  {
    seq: 12,
    ts: 1731800000.9,
    type: "run_status",
    data: { run_id: "20261116_201500_a1b2c3", status: "SUCCESS" },
  },
];

describe("applyRunEvent reducer", () => {
  it("reduces recorded foo_or_woo events into the final RunState", () => {
    const initial = createInitialRunState(
      "20261116_201500_a1b2c3",
      "workflows/foo_or_woo.yaml",
    );

    const pausedState = reduceRunEvents(
      initial,
      RECORDED_FOO_OR_WOO_EVENTS.slice(0, 6),
    );
    expect(pausedState.nodes.pick.status).toBe("WAITING_FOR_USER");
    expect(pausedState.nodes.echo.status).toBe("PENDING");
    expect(pausedState.checkpoints).toHaveLength(1);
    expect(pausedState.checkpoints[0].question).toBe("foo or woo?");
    expect(pausedState.checkpoints[0].answered_at).toBeNull();

    const finalState = reduceRunEvents(initial, RECORDED_FOO_OR_WOO_EVENTS);
    expect(finalState.status).toBe("SUCCESS");
    expect(finalState.nodes.pick.status).toBe("SUCCESS");
    expect(finalState.nodes.pick.attempt).toBe(2);
    expect(finalState.nodes.echo.status).toBe("SUCCESS");
    expect(finalState.nodes.echo.attempt).toBe(1);
    expect(finalState.checkpoints[0].answered_at).toBe(1731800000.4);
  });

  it("handles stage_approval and stage_resolved events", () => {
    let state = createInitialRunState("r1");
    state = applyRunEvent(state, {
      seq: 1,
      ts: 10,
      type: "stage_approval",
      data: { run_id: "r1", stage_id: "ask", title: "1. Ask", fields: [], kind: "input", occurrence_id: "first" },
    });
    expect(state.stage_gates.ask.status).toBe("WAITING");
    expect(state.stage_gates.ask.kind).toBe("input");

    state = applyRunEvent(state, {
      seq: 2,
      ts: 20,
      type: "stage_resolved",
      data: { run_id: "r1", stage_id: "ask", kind: "input", occurrence_id: "first" },
    });
    expect(state.stage_gates.ask.status).toBe("APPROVED");
    expect(state.stage_gates.ask.kind).toBe("input");
    expect(state.stage_gates.ask.decided_at).toBe(20);

    // Subsequent approval gate on the same stage transitions cleanly to WAITING
    state = applyRunEvent(state, {
      seq: 3,
      ts: 30,
      type: "stage_approval",
      data: { run_id: "r1", stage_id: "ask", title: "1. Ask", fields: [], kind: "approval", occurrence_id: "end" },
    });
    expect(state.stage_gates.ask.status).toBe("WAITING");
    expect(state.stage_gates.ask.kind).toBe("approval");

    expect(applyRunEvent(state, {
      seq: 2, ts: 20, type: "stage_resolved",
      data: {run_id: "r1", stage_id: "ask", kind: "input", occurrence_id: "first"},
    })).toBe(state);
    state = applyRunEvent(state, {
      seq: 4,
      ts: 40,
      type: "stage_resolved",
      data: { run_id: "r1", stage_id: "ask", kind: "approval", occurrence_id: "end" },
    });
    expect(state.stage_gates.ask.status).toBe("APPROVED");
    expect(state.stage_gates.ask.kind).toBe("approval");
    expect(state.stage_gates.ask.decided_at).toBe(40);
  });

  it("propagates node warnings from node_status and clears them on retry", () => {
    let state = createInitialRunState("r1");
    state = applyRunEvent(state, {
      seq: 1,
      ts: 10,
      type: "node_status",
      data: {
        run_id: "r1",
        node_id: "ingest",
        status: "SUCCESS",
        cache_hit: false,
        attempt: 1,
        exit_code: 0,
        warnings: ["lang=fr"],
      },
    });
    expect(state.nodes.ingest.warnings).toEqual(["lang=fr"]);

    state = applyRunEvent(state, {
      seq: 2,
      ts: 20,
      type: "node_status",
      data: {
        run_id: "r1",
        node_id: "ingest",
        status: "RUNNING",
        cache_hit: false,
        attempt: 2,
        warnings: [],
      },
    });
    expect(state.nodes.ingest.warnings).toEqual([]);
  });

  it("clears stale run error on run_status PENDING", () => {
    const failed = {
      ...createInitialRunState("r1"),
      status: "FAILED" as const,
      error: "Failed node(s): pick",
    };
    const pending = applyRunEvent(failed, {
      seq: 2,
      ts: 30,
      type: "run_status",
      data: { run_id: "r1", status: "PENDING" },
    });
    expect(pending.status).toBe("PENDING");
    expect(pending.error).toBeNull();
  });

  it.each(["PENDING", "RUNNING"] as const)("clears the last attempt's node error on %s", (status) => {
    const nodeStatus = (data: object) => ({
      seq: 1,
      ts: 30,
      type: "node_status" as const,
      data: { run_id: "r1", node_id: "pick", cache_hit: false, attempt: 1, status: "FAILED" as const, warnings: [], ...data },
    });
    const failed = applyRunEvent(
      createInitialRunState("r1"),
      nodeStatus({ exit_code: 1, error: "connection reset" }),
    );
    expect(failed.nodes.pick).toMatchObject({ exit_code: 1, error: "connection reset" });
    const restarted = applyRunEvent(failed, nodeStatus({ status }));
    expect(restarted.nodes.pick).toMatchObject({ status, exit_code: null, error: null });
  });
});

it("preserves decision history and the replacement draft when old checkpoint events replay", () => {
  const initial = createInitialRunState("r");
  const old = {
    sequence: 1, occurrence_id: "n.cp_0", kind: "checkpoint", questions: [], fields: [],
    answer: null, input_sources: {}, created_at: 1, decided_at: 2,
    outcome: "canceled", historical_detail: "recorded",
  } as const;
  const state: typeof initial = {
    ...initial,
    decisions: [{ ...old, fields: [], questions: [] }, {
      ...old, fields: [], questions: [], sequence: 2, occurrence_id: "replacement",
      outcome: "open", created_at: 3, decided_at: null,
    }],
    checkpoints: [{ occurrence_id: "replacement", checkpoint_id: "cp_0",
      node_id: "n", question: "New prompt", questions: [], allow_freeform: true, created_at: 3 }],
  };
  const data = {run_id: "r", node_id: "n", checkpoint_id: "cp_0", occurrence_id: "n.cp_0"};
  const replay = reduceRunEvents(state, [
    {seq: 1,ts: 1,type: "node_checkpoint",data:{...data,question:"Old prompt",allow_freeform:true,questions:[]}},
    {seq: 2,ts: 2,type: "checkpoint_resolved",data},
  ]);
  expect(replay.checkpoints).toEqual(state.checkpoints);
  expect(replay.decisions).toBe(state.decisions);
});

it("reconciles overlapping notifications with the newest stored snapshot", async () => {
  const first = createInitialRunState("r");
  const last = { ...first, cancel_requested: true };
  let finish!: (state: typeof first) => void;
  const pending = new Promise<typeof first>(resolve => { finish = resolve; });
  const published: typeof first[] = [];
  let calls = 0;
  const refresh = snapshotRefresh(
    () => ++calls === 1 ? pending : Promise.resolve(last),
    snapshot => published.push(snapshot),
    () => true,
  );
  const completed = refresh();
  void refresh();
  void refresh();
  finish(first);
  await completed;
  expect(calls).toBe(2);
  expect(published).toEqual([last]);
});

describe("operation progress", () => {
  const bar: NodeProgress = { desc: "Reviewing", n: 3, total: 10, unit: "it", postfix: "", started_at: 100, updated_at: 110 };
  const status = (value: "PENDING" | "RUNNING" | "FAILED", attempt: number): RunEvent => ({
    seq: 1, ts: 1, type: "node_status",
    data: { run_id: "r", node_id: "n", status: value, cache_hit: false, attempt, warnings: [] },
  });
  const progress: RunEvent = { ts: 2, type: "node_progress", data: { run_id: "r", node_id: "n", progress: bar } };
  const running = () => reduceRunEvents(createInitialRunState("r"), [status("RUNNING", 1), progress]);

  it("stores progress without asking for a snapshot", () => {
    expect(running().nodes.n.progress).toEqual(bar);
    expect(needsRunSnapshot(progress, running())).toBe(false);
  });

  it("ignores progress of a node it does not know", () => {
    const empty = createInitialRunState("r");
    expect(applyRunEvent(empty, progress)).toBe(empty);
  });

  it("keeps the bar for the same attempt and drops it for a new one", () => {
    expect(applyRunEvent(running(), status("FAILED", 1)).nodes.n.progress).toEqual(bar);
    expect(applyRunEvent(running(), status("RUNNING", 2)).nodes.n.progress).toBeNull();
  });

  it("keeps the saved item count for the same attempt and drops it for a new one", () => {
    const counted = running();
    counted.nodes.n = { ...counted.nodes.n, saved_items: { done: 3, total: 10 } };
    expect(applyRunEvent(counted, status("FAILED", 1)).nodes.n.saved_items).toEqual({ done: 3, total: 10 });
    expect(applyRunEvent(counted, status("RUNNING", 2)).nodes.n.saved_items).toBeNull();
  });

  it("does not let an older snapshot move a live bar back", () => {
    const live = running();
    const snapshot = (nodeStatus: "PENDING" | "RUNNING", value: NodeProgress | null, attempt = 1): RunState => ({
      ...live, nodes: { n: { ...live.nodes.n, status: nodeStatus, attempt, progress: value } },
    });
    const older = { ...bar, n: 1, updated_at: 105 };
    const newer = { ...bar, n: 5, updated_at: 115 };
    expect(keepNewerProgress(live, snapshot("RUNNING", older)).nodes.n.progress).toEqual(bar);
    expect(keepNewerProgress(live, snapshot("RUNNING", null)).nodes.n.progress).toEqual(bar);
    expect(keepNewerProgress(live, snapshot("RUNNING", newer)).nodes.n.progress).toEqual(newer);
    // A reset or a new attempt starts without the old bar.
    expect(keepNewerProgress(live, snapshot("PENDING", null)).nodes.n.progress).toBeNull();
    expect(keepNewerProgress(live, snapshot("RUNNING", null, 2)).nodes.n.progress).toBeNull();
  });
});
