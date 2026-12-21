import { useId } from "react";
import type { DecisionOccurrence, RunState, WidgetSpec } from "../api/types.gen";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { displayValue } from "../utils/displayValue";
import { TypedValueHost, extractAllowedArtifacts } from "../widgets";
import { stageActionId, type RunStage } from "./runStages";

function DecisionAnswer({ runId, decision }: { runId: string; decision: DecisionOccurrence }) {
  const { answer, kind, outcome, questions, fields, typed } = decision;
  const answers = answer !== null && typeof answer === "object" ? answer as Record<string, unknown> : {};
  if (kind === "dag_changed") return null;
  if (kind === "duplicated_from") {
    const source = decision.label?.replace(/^Duplicated from\s+/, "");
    return source ? <p>Source run: <code>{source}</code></p> : null;
  }
  if (kind === "node_reset" && decision.reset) {
    const { roots, affected_nodes } = decision.reset;
    return (
      <div className="space-y-0.5">
        <p>Roots: {roots.join(", ")}</p>
        {affected_nodes.length > roots.length && <p>Affected: {affected_nodes.join(", ")}</p>}
      </div>
    );
  }
  if (outcome !== "answered" && outcome !== "superseded") return <p>{outcome}</p>;
  if (outcome === "superseded" && answer == null) return <p>{outcome}</p>;
  const badge = outcome === "superseded" ? <p className="opacity-75">superseded</p> : null;
  if (kind === "approval") return <>{badge}<p>Approved</p></>;
  if (kind === "input") {
    return <>{badge}<dl className="space-y-1">{Object.entries(answers).map(([key, value]) => {
      const matchedField = fields.find(field => field.ref === `$${key}`);
      const label = matchedField?.label ?? key;
      const sourceText = decision.input_sources[key];
      return (
        <div key={key}>
          <dt>{label}</dt>
          <dd className="font-mono whitespace-pre-wrap">
            {matchedField?.value_type ? (
              <div className="mt-0.5 space-y-0.5 font-sans">
                <TypedValueHost
                  label={label}
                  bindingId={`history-in:${runId}:${decision.sequence}:${key}`}
                  valueType={matchedField.value_type}
                  widget={matchedField.widget}
                  resolvedValue={{
                    value,
                    hasValue: true,
                    defaultValue: null,
                    hasDefault: false,
                  }}
                  hostEditable={false}
                  testId={`history-input-typed-${decision.sequence}-${key}`}
                />
                {sourceText && <small className="font-mono text-[11px]">{sourceText}</small>}
              </div>
            ) : (
              <>{displayValue(value)}{sourceText && ` · ${sourceText}`}</>
            )}
          </dd>
        </div>
      );
    })}</dl></>;
  }
  if (kind === "checkpoint" && typed && Object.hasOwn(answers, "$typed")) {
    const typedValue = answers.$typed;
    const widgetSpec = (typed.widget as WidgetSpec | null | undefined) ?? null;
    const widgetId =
      typeof typed.widget_id === "string"
        ? typed.widget_id
        : (widgetSpec?.id ?? null);
    const context =
      typed.context && typeof typed.context === "object" && !Array.isArray(typed.context)
        ? (typed.context as Record<string, unknown>)
        : {};
    return (
      <>
        {badge}
        <div className="mt-1">
          <TypedValueHost
            label={decision.label || `${decision.node_id ?? "node"}.${decision.checkpoint_id ?? "cp"}`}
            bindingId={`history-cp:${runId}:${decision.sequence}`}
            valueType={{
              id: String(typed.id ?? ""),
              version: Number(typed.version ?? 1),
              json_schema:
                (typed.json_schema as Record<string, unknown> | undefined) ?? null,
            }}
            widget={widgetSpec}
            widgetId={widgetId}
            resolvedValue={{
              value: typedValue,
              hasValue: true,
              defaultValue: null,
              hasDefault: false,
            }}
            context={context}
            artifacts={extractAllowedArtifacts(typed.sources)}
            artifactGrantSource={{ runId, occurrenceId: decision.occurrence_id }}
            hostEditable={false}
            testId={`history-typed-${decision.sequence}`}
          />
        </div>
      </>
    );
  }
  if (typeof answer === "string") return <>{badge}<p className="whitespace-pre-wrap">{answer}</p></>;
  return <>{badge}<dl>{Object.entries(answers).map(([id, value]) => (
    <div key={id}>
      <dt className="whitespace-pre-wrap">{questions.find(question => question.id === id)?.question ?? id}</dt>
      <dd className="font-mono whitespace-pre-wrap">
        {Array.isArray(value) ? value.map(displayValue).join(", ") : displayValue(value)}
      </dd>
    </div>
  ))}</dl></>;
}

function decisionTitle(decision: DecisionOccurrence) {
  switch (decision.kind) {
    case "dag_changed": return "Change applied";
    case "node_reset": return "Operations reset";
    case "duplicated_from": return "Run duplicated";
    case "input": return decision.outcome === "answered" ? "Stage inputs submitted" : "Stage inputs";
    case "approval": return "Stage approval";
    case "checkpoint":
      if (decision.label?.startsWith("Proposed graph patch:")) {
        if (decision.answer === "Approve Patch") return "Repair approved";
        if (decision.answer === "Ignore") return "Repair ignored";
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
          {reason && <MarkdownPreviewer content={reason} allowLinks={false} />}
          {decision.historical_detail === "partial" && <p>Some historical detail is unavailable.</p>}
          <DecisionAnswer runId={run.id} decision={decision} />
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
