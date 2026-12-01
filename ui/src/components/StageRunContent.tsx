import { useId } from "react";
import type { DecisionOccurrence, RecordedPort, RunState } from "../api/types.gen";
import { buildOutputPreviewTarget, type ArtifactPreviewTarget } from "../graph/NodeInspector";
import { describeRecordedPort } from "../graph/recordedPorts";
import { detectPreviewKind } from "../previewers/ArtifactPreviewDialog";
import { StageTextExcerpt, excerpt } from "./StageTextExcerpt";
import { SubmittedStageInputs, displayValue } from "./SubmittedStageInputs";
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
  const preview = kind === "file" ? detectPreviewKind(media, filename) : undefined;
  const textFile = media?.startsWith("text/") || preview === "json" || /\.(txt|md|csv|tsv|log)$/i.test(filename ?? "");
  return (
    <li className="space-y-1 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <strong>{label}</strong>
        {label !== refName && <code className="text-[var(--text-secondary)]">{refName}</code>}
      </div>
      {target ? (
        <>
          {(kind === "scalar" || filename) && (
            <p className="whitespace-pre-wrap font-mono">{filename ?? excerpt(displayValue(recordedValue(record)))}</p>
          )}
          {preview === "image" && <img loading="lazy" className="max-h-40 max-w-full object-contain" src={target.url} alt={label} />}
          {preview === "audio" && <audio controls preload="none" className="h-9 max-w-full" src={target.url} aria-label={label} />}
          {kind === "file" && textFile && ("size_bytes" in manifest && manifest.size_bytes === 0 ? <p>Empty text</p> : <StageTextExcerpt key={target.url} url={target.url} />)}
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
  const outputs = new Map(stageRecords.filter(record => record.direction === "output").map(record => [portRef(record), record]));
  const featured = stage.definition?.outputs ?? [];
  const otherOutputs = stage.nodes.flatMap(node => stageRecords.filter(record =>
    record.node_id === node.id && record.direction === "output" &&
    !featured.some(field => field.ref === portRef(record))
  ));
  const fallback = !featured.length && otherOutputs.find(record => record.status === "produced");
  const visible = fallback ? [{ ref: portRef(fallback), label: `${fallback.node_id}.${fallback.port}` }] : featured;
  const remaining = [
    ...otherOutputs.filter(record => record !== fallback),
    ...stageRecords.filter(record => record.node_id === stage.validator?.id &&
      record.direction === "output" && record.port !== "summary"),
  ];
  const inputAction = stage.actions.find(action => action.kind === "input");
  const pending = stage.actions.filter(action => action.kind !== "input");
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
      {pending.length > 0 && (
        <section aria-labelledby={`${id}-attention`} className="space-y-2">
          <h3 id={`${id}-attention`} className="text-sm font-semibold">Needs your attention</h3>
          {pending.map(action => (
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
      {inputAction?.kind === "input" ? (
        <StageApprovalCard runId={run.id} stageId={stage.id} stageTitle={stage.title}
          gateState={inputAction.gate} runInputs={run.run_inputs} onApproved={onApproved} />
      ) : <SubmittedStageInputs run={run} stage={stage} />}
      {(visible.length > 0 || remaining.length > 0) && (
        <section aria-labelledby={`${id}-results`} className="space-y-2">
          <h3 id={`${id}-results`} className="text-sm font-semibold">Outputs</h3>
          {visible.length > 0 && (
            <ul className="space-y-3">
              {visible.map(({ ref, label }) => (
                <Result key={ref} runId={run.id} refName={ref.slice(1)} label={label ?? ref.split(".")[1]}
                  record={outputs.get(ref)} onPreviewArtifact={onPreviewArtifact} />
              ))}
            </ul>
          )}
          {remaining.length > 0 && (
            <details>
              <summary className="cursor-pointer font-semibold">View all outputs</summary>
              <ul className="mt-2 space-y-3">
                {remaining.map(record => (
                  <Result key={portRef(record)} runId={run.id} refName={portRef(record).slice(1)} label={`${record.node_id}.${record.port}`}
                    record={record} onPreviewArtifact={onPreviewArtifact} />
                ))}
              </ul>
            </details>
          )}
        </section>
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
