import type {
  CheckpointState,
  NodeRunState,
  RunEvent,
  RunState,
  StageGateState,
} from "./types.gen";

export function createInitialRunState(
  runId: string,
  workflowPath = "",
): RunState {
  return {
    id: runId,
    workflow_path: workflowPath,
    workflow_sha256: "",
    status: "RUNNING",
    run_inputs: {},
    input_sources: {},
    decisions: [],
    recorded_ports: [],
    input_review_mode: "missing",
    owner_pid: null,
    cancel_requested: false,
    pinned: false,
    created_at: 0,
    started_at: null,
    finished_at: null,
    error: null,
    nodes: {},
    checkpoints: [],
    stage_gates: {},
  };
}

export function applyRunEvent(state: RunState, event: RunEvent): RunState {
  switch (event.type) {
    case "run_status": {
      return {
        ...state,
        status: event.data.status,
        title: event.data.title === undefined ? state.title : event.data.title,
        error:
          event.data.status === "RUNNING" || event.data.status === "PENDING"
            ? (event.data.error ?? null)
            : (event.data.error ?? state.error ?? null),
      };
    }
    case "node_status": {
      const existing: NodeRunState | undefined =
        state.nodes[event.data.node_id];
      // A node that starts again drops the outcome of its last attempt.
      const restarted = event.data.status === "RUNNING" || event.data.status === "PENDING";
      const updatedNode: NodeRunState = {
        node_id: event.data.node_id,
        status: event.data.status,
        cache_hit: event.data.cache_hit,
        cache_key: existing?.cache_key ?? null,
        attempt: event.data.attempt,
        exit_code: event.data.exit_code ?? (restarted ? null : existing?.exit_code) ?? null,
        error: event.data.error ?? (restarted ? null : existing?.error) ?? null,
        warnings: restarted ? [] : (event.data.warnings ?? existing?.warnings ?? []),
        started_at: existing?.started_at ?? null,
        finished_at: existing?.finished_at ?? null,
        // A new attempt starts without the bar of the last one.
        progress: existing?.attempt === event.data.attempt ? (existing.progress ?? null) : null,
        saved_items: existing?.attempt === event.data.attempt ? (existing.saved_items ?? null) : null,
      };
      return {
        ...state,
        nodes: {
          ...state.nodes,
          [event.data.node_id]: updatedNode,
        },
      };
    }
    case "node_checkpoint": {
      const existingCp = state.checkpoints.find(
        (cp) =>
          cp.node_id === event.data.node_id &&
          cp.checkpoint_id === event.data.checkpoint_id,
      );
      const occurrence = event.data.occurrence_id ?? `${event.data.node_id}.${event.data.checkpoint_id}`;
      if (state.decisions.some(d => d.kind === "checkpoint" && d.occurrence_id === occurrence && d.outcome !== "open")) return state;
      if (existingCp?.occurrence_id && existingCp.occurrence_id !== occurrence && existingCp.created_at >= event.ts) return state;
      // Do not revert an already-resolved checkpoint when historical SSE events replay
      if (existingCp && existingCp.answered_at !== null && existingCp.answered_at !== undefined) {
        return state;
      }
      const newCp: CheckpointState = {
        occurrence_id: occurrence,
        node_id: event.data.node_id,
        checkpoint_id: event.data.checkpoint_id,
        question: event.data.question,
        options: event.data.options ?? null,
        allow_freeform: event.data.allow_freeform,
        questions: event.data.questions ?? [],
        typed: event.data.typed ?? existingCp?.typed ?? null,
        graph_patch: event.data.graph_patch ?? existingCp?.graph_patch ?? null,
        answer: null,
        answers: null,
        created_at: existingCp?.created_at ?? event.ts,
        answered_at: null,
      };
      const filtered = state.checkpoints.filter(
        (cp) =>
          !(
            cp.node_id === newCp.node_id &&
            cp.checkpoint_id === newCp.checkpoint_id
          ),
      );
      return {
        ...state,
        checkpoints: [...filtered, newCp],
      };
    }
    case "checkpoint_resolved": {
      const updatedCheckpoints = state.checkpoints.map((cp) =>
        cp.node_id === event.data.node_id &&
        cp.checkpoint_id === event.data.checkpoint_id &&
        (!cp.occurrence_id || cp.occurrence_id === (event.data.occurrence_id ?? `${cp.node_id}.${cp.checkpoint_id}`)) && cp.answered_at == null
          ? { ...cp, answered_at: event.ts }
          : cp,
      );
      return {
        ...state,
        checkpoints: updatedCheckpoints,
      };
    }
    case "stage_approval": {
      const prevGate = state.stage_gates[event.data.stage_id];
      const eventKind = event.data.kind ?? "approval";
      const occurrenceId = event.data.occurrence_id;
      // Historical events without IDs cannot identify an actionable gate.
      if (!occurrenceId || (prevGate && event.ts < prevGate.created_at)) return state;
      if (state.decisions.some(d => d.kind === eventKind && d.occurrence_id === occurrenceId && d.outcome !== "open")) return state;
      const sameOccurrence = prevGate?.occurrence_id === occurrenceId;
      if (sameOccurrence && prevGate.status === "APPROVED") return state;
      const gate: StageGateState = {
        stage_id: event.data.stage_id,
        kind: eventKind,
        occurrence_id: occurrenceId,
        fields: event.data.fields,
        status: "WAITING",
        created_at: sameOccurrence ? prevGate.created_at : event.ts,
        decided_at: null,
      };
      return {
        ...state,
        stage_gates: {
          ...state.stage_gates,
          [event.data.stage_id]: gate,
        },
      };
    }
    case "stage_resolved": {
      const prev: StageGateState | undefined =
        state.stage_gates[event.data.stage_id];
      const occurrenceId = event.data.occurrence_id;
      if (!occurrenceId || (prev && prev.occurrence_id !== occurrenceId)) return state;
      const eventKind = event.data.kind ?? prev?.kind ?? "approval";
      const gate: StageGateState = {
        stage_id: event.data.stage_id,
        kind: eventKind,
        occurrence_id: occurrenceId,
        fields: prev?.fields ?? [],
        status: "APPROVED",
        created_at: prev?.created_at ?? event.ts,
        decided_at: event.ts,
      };
      return {
        ...state,
        stage_gates: {
          ...state.stage_gates,
          [event.data.stage_id]: gate,
        },
      };
    }
    case "node_progress": {
      const node = state.nodes[event.data.node_id];
      if (!node) return state;
      return {
        ...state,
        nodes: { ...state.nodes, [node.node_id]: { ...node, progress: event.data.progress } },
      };
    }
    case "node_log": {
      return state;
    }
  }
}

/**
 * A snapshot can be read before the latest ``node_progress`` event and arrive after it. Keep the
 * newer progress of the same attempt, so that the bar does not move back.
 */
export function keepNewerProgress(previous: RunState | null, latest: RunState): RunState {
  if (!previous || previous.id !== latest.id) return latest;
  const nodes = { ...latest.nodes };
  for (const [nodeId, node] of Object.entries(latest.nodes ?? {})) {
    const known = previous.nodes[nodeId];
    if (!known?.progress || known.attempt !== node.attempt || known.status !== node.status) continue;
    if (node.progress && node.progress.updated_at >= known.progress.updated_at) continue;
    nodes[nodeId] = { ...node, progress: known.progress };
  }
  return { ...latest, nodes };
}

export function reduceRunEvents(
  initialState: RunState,
  events: ReadonlyArray<RunEvent>,
): RunState {
  return events.reduce(applyRunEvent, initialState);
}
