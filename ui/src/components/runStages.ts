import type {
  CheckpointState, DecisionOccurrence, NodeRunState, NodeSpec, RunState, Stage, StageGateState, Workflow,
} from "../api/types.gen";
import { DEFAULT_STAGE_ID, DEFAULT_STAGE_TITLE, getOrderedStageIds } from "../graph/layout";
import { extractValidatorStageId, isStageValidatorNodeId, stageValidatorNodeId } from "../graph/types";

export type StageNode = { id: string; spec?: NodeSpec; state?: NodeRunState };
type StageAction = { id: string; time: number } & (
  { kind: "checkpoint"; checkpoint: CheckpointState } |
  { kind: "input" | "approval"; gate: StageGateState }
);

export function stageActionId(runId: string, stageId: string, action: StageAction) {
  return JSON.stringify([runId, stageId, action.kind, action.id]);
}

export function stageOfNode(workflow: Workflow, nodeId: string) {
  return extractValidatorStageId(nodeId) ?? (workflow.nodes?.[nodeId]?.stage || DEFAULT_STAGE_ID);
}

export function checkpointOccurrence(checkpoint: CheckpointState) {
  return checkpoint.occurrence_id ?? `${checkpoint.node_id}.${checkpoint.checkpoint_id}`;
}

export interface RunStage {
  id: string;
  title: string;
  definition?: Stage;
  nodes: StageNode[];
  validator?: StageNode;
  actions: StageAction[];
  decisions: DecisionOccurrence[];
  status: string;
  blocker?: string;
  completed: number;
  total: number;
  running: number;
  failedNode?: StageNode;
}

const isRunning = (node: StageNode) => node.state?.status === "RUNNING" || node.state?.status === "BUILDING_ENVIRONMENT";
const ACTIVE_RUN_STATUSES = ["PENDING", "RUNNING", "WAITING_FOR_USER"];

function isRunActive(run: RunState | null | undefined): run is RunState {
  return Boolean(run && !run.cancel_requested && ACTIVE_RUN_STATUSES.includes(run.status));
}

function isOpenCheckpoint(
  checkpoint: CheckpointState,
  occurrences: ReadonlyMap<string, DecisionOccurrence>,
): boolean {
  return checkpoint.answered_at == null &&
    (occurrences.get(`checkpoint:${checkpointOccurrence(checkpoint)}`)?.outcome ?? "open") === "open";
}

function compareDecisionOrder(
  aSequence: number | undefined,
  aTime: number,
  bSequence: number | undefined,
  bTime: number,
): number {
  if (aSequence !== undefined || bSequence !== undefined) {
    return (aSequence ?? Infinity) - (bSequence ?? Infinity);
  }
  return aTime - bTime;
}

export function getOpenNodeCheckpoints(
  run: RunState | null | undefined,
  nodeId: string,
): CheckpointState[] {
  if (!isRunActive(run)) return [];
  const occurrences = new Map((run.decisions ?? []).map(d => [`${d.kind}:${d.occurrence_id}`, d]));
  return (run.checkpoints ?? [])
    .filter(cp => cp.node_id === nodeId && isOpenCheckpoint(cp, occurrences))
    .sort((a, b) => compareDecisionOrder(
      occurrences.get(`checkpoint:${checkpointOccurrence(a)}`)?.sequence,
      a.created_at,
      occurrences.get(`checkpoint:${checkpointOccurrence(b)}`)?.sequence,
      b.created_at,
    ));
}

export function getRunStages(workflow: Workflow, run?: RunState | null): RunStage[] {
  const stageIds = new Set(getOrderedStageIds(workflow));
  const nodeIds = new Set([...Object.keys(workflow.nodes ?? {}), ...Object.keys(run?.nodes ?? {})]);
  const members = new Map<string, StageNode[]>();
  for (const id of nodeIds) {
    const stage = stageOfNode(workflow, id);
    stageIds.add(stage);
    if (isStageValidatorNodeId(id)) continue;
    const nodes = members.get(stage) ?? [];
    nodes.push({ id, spec: workflow.nodes?.[id], state: run?.nodes[id] });
    members.set(stage, nodes);
  }
  for (const id of Object.keys(run?.stage_gates ?? {})) stageIds.add(id);

  const active = isRunActive(run);
  const decisions = run?.decisions ?? [];
  const occurrences = new Map(decisions.map(d => [`${d.kind}:${d.occurrence_id}`, d]));
  const actions = new Map<string, StageAction[]>();
  function addAction(stageId: string, action: StageAction) {
    stageIds.add(stageId);
    const stageActions = actions.get(stageId) ?? [];
    stageActions.push(action);
    actions.set(stageId, stageActions);
  }
  if (active) {
    for (const gate of Object.values(run.stage_gates)) {
      if (gate.status === "WAITING") {
        addAction(gate.stage_id, { kind: gate.kind, id: gate.occurrence_id, time: gate.created_at, gate });
      }
    }
    for (const checkpoint of run.checkpoints) {
      if (isOpenCheckpoint(checkpoint, occurrences)) {
        const id = checkpointOccurrence(checkpoint);
        const owner = occurrences.get(`checkpoint:${id}`)?.stage_id ?? stageOfNode(workflow, checkpoint.node_id);
        addAction(owner, { kind: "checkpoint", id, time: checkpoint.created_at, checkpoint });
      }
    }
  }

  // SSE can announce an action before the next SQLite snapshot supplies its sequence.
  const requestFor = ({ kind, id }: StageAction) => occurrences.get(`${kind}:${id}`);
  let priorBlocker: string | undefined;
  return [...stageIds].map((id, stageIndex) => {
    const definition = workflow.stages?.[id];
    const title = definition?.title || (id === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : id);
    const nodes = members.get(id) ?? [];
    const validatorId = stageValidatorNodeId(id);
    const validator = definition?.validator || run?.nodes[validatorId] ? {
      id: validatorId,
      spec: definition?.validator ? { op: definition.validator.op, title: "Stage validator", stage: id } : undefined,
      state: run?.nodes[validatorId],
    } : undefined;
    const live = nodes.filter(node => !node.spec?.meta?.superseded_by);
    const work = validator ? [...live, validator] : live;
    const completed = live.filter(node => node.state?.status === "SUCCESS").length;
    const running = work.filter(isRunning).length;
    const failedNode = work.find(node => node.state?.status === "FAILED");
    const ready = (actions.get(id) ?? [])
      .filter(action => (requestFor(action)?.outcome ?? "open") === "open")
      .sort((a, b) => compareDecisionOrder(
        requestFor(a)?.sequence,
        a.time,
        requestFor(b)?.sequence,
        b.time,
      ));
    const total = live.length;
    const gate = run?.stage_gates[id];
    const approved = !definition?.require_approval || run?.status === "SUCCESS" ||
      (gate?.kind === "approval" && gate.status === "APPROVED");
    const complete = completed === total && approved && (!validator || validator.state?.status === "SUCCESS");

    let status = run ? "PENDING" : "DRAFT";
    let blocker: string | undefined;
    if (ready.length || active && work.some(node => node.state?.status === "WAITING_FOR_USER")) {
      status = "WAITING";
      const first = ready[0];
      blocker = first?.kind === "input" ? "Stage inputs required"
        : first?.kind === "approval" ? "Stage approval required"
        : first?.kind === "checkpoint" && first.checkpoint.graph_patch ? "Repair approval required"
        : "Waiting for answers";
      if (ready.length > 1) blocker += ` · ${ready.length} requests`;
    } else if (running) {
      status = "RUNNING";
    } else if (failedNode) {
      status = "FAILED";
      blocker = `${failedNode.spec?.title || failedNode.id} failed`;
    } else if (work.some(node => node.state?.status === "CANCELED")) {
      status = "CANCELED";
    } else if (work.some(node => node.state?.status === "BLOCKED")) {
      status = "BLOCKED";
      blocker = priorBlocker ? `Waiting for ${priorBlocker}` : "Upstream operation failed or was canceled";
    } else if (run && complete) {
      status = "COMPLETED";
    } else if (run && priorBlocker) {
      blocker = `Waiting for ${priorBlocker}`;
    }
    if (run && status !== "COMPLETED") priorBlocker ??= title;

    return {
      id, title, definition, nodes, validator, actions: ready, status, blocker, completed, total, running, failedNode,
      decisions: decisions.filter(d => {
        if (d.kind === "node_reset" && d.reset) {
          return d.reset.affected_nodes.some(node => stageOfNode(workflow, node) === id);
        }
        if (d.kind === "duplicated_from") {
          return stageIndex === 0;
        }
        return (d.stage_id ?? (d.node_id ? stageOfNode(workflow, d.node_id) : null)) === id;
      })
        .sort((a, b) => a.sequence - b.sequence),
    };
  });
}
