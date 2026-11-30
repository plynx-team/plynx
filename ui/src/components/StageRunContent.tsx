import { useId } from "react";
import type { DecisionOccurrence, RecordedPort, RunState } from "../api/types.gen";
import { buildOutputPreviewTarget, type ArtifactPreviewTarget } from "../graph/NodeInspector";
import { describeRecordedPort } from "../graph/recordedPorts";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { CheckpointCard } from "../stepper/CheckpointCard";
import { StageApprovalCard } from "../stepper/StageApprovalCard";
import type { RunStage } from "./runStages";

interface StageRunContentProps {
  run: RunState;
  stage: RunStage;
  onApproved?: (stageId: string) => void;
  onCheckpointAnswered?: () => void;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
}

const portRef = (record: RecordedPort) => `$${record.node_id}.${record.port}`;
const isPatch = (decision: DecisionOccurrence) =>
  decision.kind === "checkpoint" && decision.label?.startsWith("Proposed graph patch:");
const proposalReason = (decision: DecisionOccurrence) =>
  decision.label?.replace(/^Proposed graph patch:\s*/, "") ?? "";

function formatValue(value: unknown): string {
  return JSON.stringify(value) ?? "Unavailable";
}

function recordedValue(record?: RecordedPort) {
  const value = record?.value;
  if (record?.status !== "submitted" && value && typeof value === "object" && "kind" in value) {
    if (value.kind === "scalar" && "value" in value) return value.value;
    if (value.kind === "file" && "path" in value) return value.path;
    if (value.kind === "file" && "filename" in value) return value.filename;
    if (value.kind === "directory" && "path" in value) return value.path;
  }
  return value;
}

function Result({ runId, label, refName, record, onPreviewArtifact }: {
  runId: string;
  label: string;
  refName: string;
  record?: RecordedPort;
  onPreviewArtifact?: StageRunContentProps["onPreviewArtifact"];
}) {
  const value = record?.value;
  const manifest = value && typeof value === "object" ? value : {};
  const kind = "kind" in manifest ? manifest.kind : undefined;
  const media = "media" in manifest && typeof manifest.media === "string" ? manifest.media : undefined;
  const filename = "filename" in manifest && typeof manifest.filename === "string" ? manifest.filename : undefined;
  const target = record?.status === "produced" ? {
    ...buildOutputPreviewTarget(runId, record.node_id, { name: record.port, type: kind === "file" ? "file" : "json", media }),
    title: label,
  } : undefined;
  if (target && filename) target.filename = filename;
  return (
    <li className="space-y-1 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <strong>{label}</strong>
        {label !== refName && <code className="text-[var(--text-secondary)]">{refName}</code>}
      </div>
      {target ? (
        <>
          {(kind === "scalar" || filename) && (
            <p className="whitespace-pre-wrap font-mono">{filename ?? formatValue(recordedValue(record))}</p>
          )}
          <div className="flex flex-wrap gap-2">
            {onPreviewArtifact && <button className="control-button" type="button" onClick={() => onPreviewArtifact(target)} aria-label={`Preview ${label}`}>Preview</button>}
            <a className="control-button" href={target.url} download={target.filename} aria-label={`Download ${label}`}>
              {kind === "directory" ? "Download manifest" : "Download"}
            </a>
          </div>
        </>
      ) : <p className="text-[var(--text-secondary)]">{describeRecordedPort(record)}</p>}
    </li>
  );
}

function DecisionAnswer({ decision }: { decision: DecisionOccurrence }) {
  const { answer, kind, outcome, questions, fields } = decision;
  const answers = answer !== null && typeof answer === "object" ? answer as Record<string, unknown> : {};
  if (kind === "dag_changed") return null;
  if (outcome !== "answered") return <p>{outcome}</p>;
  if (kind === "approval") return <p>Approved</p>;
  if (kind === "input") {
    return <dl>{Object.entries(answers).map(([key, value]) => (
      <div key={key}>
        <dt>{fields.find(field => field.ref === `$${key}`)?.label ?? key}</dt>
        <dd className="font-mono">{formatValue(value)}{decision.input_sources[key] && ` · ${decision.input_sources[key]}`}</dd>
      </div>
    ))}</dl>;
  }
  if (typeof answer === "string") return <p className="whitespace-pre-wrap">{answer}</p>;
  return <dl>{Object.entries(answers).map(([id, value]) => (
    <div key={id}>
      <dt>{questions.find(question => question.id === id)?.question ?? id}</dt>
      <dd className="font-mono">{formatValue(value)}</dd>
    </div>
  ))}</dl>;
}

function decisionTitle(decision: DecisionOccurrence) {
  switch (decision.kind) {
    case "dag_changed": return "DAG changed";
    case "input": return "Stage inputs submitted";
    case "approval": return "Stage approval";
    case "checkpoint":
      return isPatch(decision) ? "Repair approval" : decision.label || "Checkpoint";
  }
}

export function StageRunContent({ run, stage, onApproved, onCheckpointAnswered, onPreviewArtifact }: StageRunContentProps) {
  const id = useId();
  const targetId = (kind: string, occurrence: string) => `${id}-${kind}-${occurrence}`;
  const stageNodeIds = new Set(stage.nodes.map(node => node.id));
  const stageRecords = (run.recorded_ports ?? []).filter(record => stageNodeIds.has(record.node_id) || record.node_id === stage.validator?.id);
  const inputs = new Map(stageRecords.filter(record => record.direction === "input").map(record => [portRef(record), record]));
  const outputs = new Map(stageRecords.filter(record => record.direction === "output").map(record => [portRef(record), record]));
  const declaredInputs = stage.definition?.inputs ?? [];
  const featured = stage.definition?.outputs ?? [];
  const inputRefs = new Set([...declaredInputs.map(({ ref }) => ref), ...inputs.keys()]);
  const otherOutputs = [...outputs].filter(([ref, record]) =>
    !(record.node_id === stage.validator?.id && record.port === "summary") &&
    !featured.some(declaration => declaration.ref === ref)
  );
  const summary = stage.validator && outputs.get(`$${stage.validator.id}.summary`);
  const validatorSummary = summary?.status === "produced" ? recordedValue(summary) : undefined;
  const history = stage.decisions.filter(d => d.outcome !== "open");
  const liveReports = stage.actions.flatMap(action => action.kind === "checkpoint" && action.checkpoint.graph_patch ? [{
    id: action.id, reason: action.checkpoint.graph_patch.reason, kind: "live",
  }] : []);
  const reports = [
    ...history.filter(d => isPatch(d) || (d.kind === "dag_changed" && d.source === "auto"))
      .map(d => ({
        id: d.occurrence_id,
        reason: d.kind === "dag_changed" ? d.label ?? "" : proposalReason(d),
        kind: "history",
      })),
    ...liveReports,
  ];
  const warningNodes = [...stage.nodes, ...(stage.validator ? [stage.validator] : [])]
    .filter(node => node.state?.warnings?.length);

  function showDecision(kind: string, occurrence: string) {
    const target = document.getElementById(targetId(kind, occurrence));
    const details = target?.closest("details");
    if (details) details.open = true;
    target?.focus();
  }

  return (
    <div className="space-y-4 text-xs" data-testid={`stage-run-content-${stage.id}`}>
      {stage.actions.length > 0 && (
        <section aria-labelledby={`${id}-attention`} className="space-y-2">
          <h3 id={`${id}-attention`} className="text-sm font-semibold">Needs your attention</h3>
          {stage.actions.map(action => (
            <div key={`${action.kind}:${action.id}`} id={targetId("live", action.id)} tabIndex={-1}>
              {action.kind === "checkpoint" ? (
                <CheckpointCard runId={run.id} checkpoint={action.checkpoint} onAnswered={onCheckpointAnswered} />
              ) : (
                <StageApprovalCard runId={run.id} stageId={stage.id} stageTitle={stage.title}
                  gateState={action.gate} runInputs={run.run_inputs} onApproved={onApproved} />
              )}
            </div>
          ))}
        </section>
      )}
      {(featured.length > 0 || otherOutputs.length > 0) && (
        <section aria-labelledby={`${id}-results`} className="space-y-2">
          <h3 id={`${id}-results`} className="text-sm font-semibold">Results</h3>
          {featured.length > 0 && (
            <ul className="space-y-3">
              {featured.map(({ ref, label }) => (
                <Result key={ref} runId={run.id} refName={ref.slice(1)} label={label ?? ref.split(".")[1]}
                  record={outputs.get(ref)} onPreviewArtifact={onPreviewArtifact} />
              ))}
            </ul>
          )}
          {otherOutputs.length > 0 && (
            <details>
              <summary className="cursor-pointer font-semibold">View outputs</summary>
              <ul className="mt-2 space-y-3">
                {otherOutputs.map(([ref, record]) => (
                  <Result key={ref} runId={run.id} refName={ref.slice(1)} label={`${record.node_id}.${record.port}`}
                    record={record} onPreviewArtifact={onPreviewArtifact} />
                ))}
              </ul>
            </details>
          )}
        </section>
      )}
      {inputRefs.size > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-semibold">Inputs used</summary>
          <dl className="mt-2 space-y-2 [overflow-wrap:anywhere]">
            {[...inputRefs].map(ref => {
              const record = inputs.get(ref);
              const name = ref.slice(1);
              const label = declaredInputs.find(field => field.ref === ref)?.label;
              const source = run.input_sources?.[name];
              return <div key={ref}>
                <dt><strong>{label ?? name}</strong>{label && <> · <code>{name}</code></>}</dt>
                <dd className="whitespace-pre-wrap font-mono">
                  {record && ["consumed", "submitted"].includes(record.status)
                    ? `${formatValue(recordedValue(record))} · ${record.status}${source ? ` · ${source}` : ""}`
                    : describeRecordedPort(record)}
                </dd>
              </div>;
            })}
          </dl>
        </details>
      )}
      {(validatorSummary != null || reports.length > 0 || warningNodes.length > 0) && (
        <section aria-labelledby={`${id}-activity`} className="space-y-2 [overflow-wrap:anywhere]">
          <h3 id={`${id}-activity`} className="text-sm font-semibold">Activity</h3>
          {warningNodes.map(node => (
            <div key={node.id}>
              <strong>{node.spec?.title || node.id} · Warnings</strong>
              <ul className="list-disc pl-4">
                {node.state?.warnings.map((warning, i) => <li key={i}>{warning}</li>)}
              </ul>
            </div>
          ))}
          {validatorSummary != null && (
            <div>
              <strong>Validator report</strong>
              <MarkdownPreviewer content={typeof validatorSummary === "string" ? validatorSummary : formatValue(validatorSummary)} allowLinks={false} />
            </div>
          )}
          {reports.map(report => (
            <div key={report.id}>
              <strong>Repair report</strong>
              <MarkdownPreviewer content={report.reason} allowLinks={false} />
              <button type="button" className="control-button" onClick={() => showDecision(report.kind, report.id)}>
                {report.kind === "live" ? "Review repair decision" : "View repair decision"}
              </button>
            </div>
          ))}
        </section>
      )}
      {history.length > 0 && (
        <details data-testid={`stage-history-${stage.id}`}>
          <summary className="cursor-pointer text-sm font-semibold">History</summary>
          <ol className="mt-2 space-y-2 [overflow-wrap:anywhere]">
            {history.map(decision => (
              <li key={decision.sequence} id={targetId(decision.kind === "dag_changed" && decision.source !== "auto" ? "receipt" : "history", decision.occurrence_id)} tabIndex={-1}>
                <strong>{decision.kind === "input" && decision.outcome !== "answered" ? "Stage inputs" : decisionTitle(decision)}</strong>
                {decision.node_id && <> · <code>{decision.node_id}</code></>}
                {decision.source && <> · {decision.source}</>}
                {decision.historical_detail === "partial" && <p>Some historical detail is unavailable.</p>}
                <DecisionAnswer decision={decision} />
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  );
}
