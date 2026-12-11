import { useId } from "react";
import type { DecisionOccurrence, RunState } from "../api/types.gen";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { displayValue } from "../utils/displayValue";
import { stageActionId, type RunStage } from "./runStages";

function DecisionAnswer({ decision }: { decision: DecisionOccurrence }) {
  const { answer, kind, outcome, questions, fields } = decision;
  const answers = answer !== null && typeof answer === "object" ? answer as Record<string, unknown> : {};
  if (kind === "dag_changed") return null;
  if (kind === "node_reset" && decision.reset) {
    const plan = decision.reset;
    return <p>{[...plan.roots, ...plan.downstream, ...plan.validators].join(", ")}</p>;
  }
  if (outcome !== "answered" && answer == null) return <p>{outcome}</p>;
  if (kind === "approval") return <p>Approved</p>;
  if (kind === "input") {
    return <dl>{Object.entries(answers).map(([key, value]) => (
      <div key={key}>
        <dt>{fields.find(field => field.ref === `$${key}`)?.label ?? key}</dt>
        <dd className="font-mono whitespace-pre-wrap">{displayValue(value)}{decision.input_sources[key] && ` · ${decision.input_sources[key]}`}</dd>
      </div>
    ))}</dl>;
  }
  if (typeof answer === "string") return <p className="whitespace-pre-wrap">{answer}</p>;
  return <dl>{Object.entries(answers).map(([id, value]) => (
    <div key={id}>
      <dt className="whitespace-pre-wrap">{questions.find(question => question.id === id)?.question ?? id}</dt>
      <dd className="font-mono whitespace-pre-wrap">
        {Array.isArray(value) ? value.map(displayValue).join(", ") : displayValue(value)}
      </dd>
    </div>
  ))}</dl>;
}

function decisionTitle(decision: DecisionOccurrence) {
  switch (decision.kind) {
    case "dag_changed": return "Change applied";
    case "node_reset": return "Nodes reset";
    case "input": return decision.outcome === "answered" ? "Stage inputs submitted" : "Stage inputs";
    case "approval": return "Stage approval";
    case "checkpoint":
      if (decision.label?.startsWith("Proposed graph patch:")) {
        if (decision.answer === "Approve Patch") return "Repair approved";
        if (decision.answer === "Reject") return "Repair rejected";
        return "Repair approval";
      }
      return decision.label || "Checkpoint";
  }
}

export function StageActivity({ run, stage, onSelectNode, collapsibleHistory }: {
  run: RunState;
  stage: RunStage;
  onSelectNode?: (id: string) => void;
  collapsibleHistory?: boolean;
}) {
  const id = useId();
  const history = stage.decisions.filter(decision => decision.outcome !== "open");
  const nodes = stage.validator ? [...stage.nodes, stage.validator] : stage.nodes;
  const warnings = nodes.filter(node => node.state?.warnings?.length);
  const report = stage.validator && run.recorded_ports?.find(port =>
    port.node_id === stage.validator?.id && port.direction === "output" &&
    port.port === "summary" && port.status === "produced")?.value;
  const summary = report && typeof report === "object" && "value" in report ? report.value : undefined;
  if (!stage.actions.length && !history.length && !warnings.length && summary == null) return null;

  function operation(id?: string | null) {
    if (!id) return null;
    return onSelectNode && nodes.some(node => node.id === id)
      ? <button type="button" className="control-button" onClick={() => onSelectNode(id)} aria-label={`Inspect ${id}`}>{id}</button>
      : <code>{id}</code>;
  }

  const receipts = <ol className="space-y-2">
      {history.map(decision => {
        const reason = decision.kind === "dag_changed" ? decision.label
          : decision.label?.startsWith("Proposed graph patch:") ? decision.label.slice("Proposed graph patch:".length).trim() : null;
        return <li key={decision.sequence} id={`${id}-${decision.sequence}`} tabIndex={-1}>
          <strong className="whitespace-pre-wrap">{decisionTitle(decision)}</strong> {operation(decision.node_id)}
          {decision.source && <small> · {decision.source}</small>}
          {decision.outcome === "superseded" && decision.answer != null && <small> · superseded</small>}
          {reason && <MarkdownPreviewer content={reason} allowLinks={false} />}
          {decision.historical_detail === "partial" && <p>Some historical detail is unavailable.</p>}
          <DecisionAnswer decision={decision} />
        </li>;
      })}
  </ol>;
  return <section aria-label="Activity" className="space-y-2 text-xs [overflow-wrap:anywhere]">
    <h3 className="font-semibold">Activity</h3>
    {history.length > 0 && (collapsibleHistory ? <>
      {history.filter(d => d.label?.startsWith("Proposed graph patch:") || (d.kind === "dag_changed" && d.source === "auto")).map(d =>
        <div key={d.sequence}>
          <MarkdownPreviewer content={d.label?.replace(/^Proposed graph patch:\s*/, "") ?? ""} allowLinks={false} />
          <button type="button" className="control-button" onClick={() => {
            const receipt = document.getElementById(`${id}-${d.sequence}`);
            const details = receipt?.closest("details");
            if (details) details.open = true;
            receipt?.focus();
          }}>View repair decision</button>
        </div>)}
      <details data-testid={`stage-history-${stage.id}`}>
        <summary className="cursor-pointer font-semibold">History</summary>
        {receipts}
      </details>
    </> : receipts)}
    <ul className="space-y-2">
      {stage.actions.map(action => {
        const cp = action.kind === "checkpoint" ? action.checkpoint : undefined;
        const questions = cp?.questions.map(question => question.question).join(" · ") || cp?.question;
        const label = cp?.graph_patch ? "Review repair decision" : cp ? `Review questions${questions ? ` · ${questions}` : ""}`
          : action.kind === "input" ? "Review stage inputs" : "Review stage approval";
        return <li key={stageActionId(run.id, stage.id, action)}>
          <button
            type="button"
            className={cp && !cp.graph_patch ? "control-button stage-question-link" : "control-button"}
            onClick={() => document.getElementById(stageActionId(run.id, stage.id, action))?.focus()}
          >
            {label}
          </button> {operation(cp?.node_id)}
        </li>;
      })}
      {warnings.map(node => <li key={node.id}>
        <strong>Warnings</strong> {operation(node.id)}
        <ul className="list-disc pl-4 whitespace-pre-wrap">{node.state?.warnings?.map((warning, i) => <li key={i}>{warning}</li>)}</ul>
      </li>)}
      {summary != null && <li>
        <strong>Validator report</strong> {operation(stage.validator?.id)}
        <MarkdownPreviewer content={typeof summary === "string" ? summary : displayValue(summary)} allowLinks={false} />
      </li>}
    </ul>
  </section>;
}
