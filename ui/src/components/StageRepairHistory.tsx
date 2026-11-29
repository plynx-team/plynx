import type { DecisionOccurrence } from "../api/types.gen";
import { isStageValidatorNodeId } from "../graph/types";

function isRepairDecision(decision: DecisionOccurrence): boolean {
  if (decision.kind === "dag_changed") return true;
  if (decision.kind !== "checkpoint" || decision.outcome === "open") return false;
  if (isStageValidatorNodeId(decision.node_id ?? "")) return true;
  return decision.questions.some(({ options }) =>
    options.length === 2 && options[0] === "Approve Patch" && options[1] === "Reject"
  );
}

function formatAnswer({ answer, outcome }: DecisionOccurrence): string {
  if (answer == null) return outcome;
  if (typeof answer === "string") return answer;
  return Object.entries(answer).map(([id, value]) =>
    `${id}: ${Array.isArray(value) ? value.join(", ") : value}`
  ).join(" · ");
}

export function StageRepairHistory({ stageId, decisions }: {
  stageId: string;
  decisions: DecisionOccurrence[];
}) {
  const history = decisions.filter(d => d.stage_id === stageId && isRepairDecision(d));
  if (!history.length) return null;

  return (
    <details className="px-3 py-1.5 text-xs">
      <summary className="cursor-pointer font-semibold">Repair history · {stageId}</summary>
      <ol className="mt-1 space-y-1">
        {history.map(d => (
          <li key={d.sequence} className="[overflow-wrap:anywhere]">
            {d.kind === "dag_changed" ? (
              <><strong>DAG changed</strong> · {d.label} ({d.source})</>
            ) : (
              <>{d.label} · <strong>{formatAnswer(d)}</strong></>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}
