import { useId } from "react";
import { StageFormError, answerCheckpoint, answerTypedCheckpoint } from "../api/client";
import type {
  CheckpointQuestionState,
  CheckpointState,
  WidgetSpec,
} from "../api/types.gen";
import { useRunActionDraft, type CheckpointDraft } from "../components/runActionDrafts";
import { FeatherIcon } from "../components/FeatherIcon";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { displayValue } from "../utils/displayValue";
import {
  TypedValueHost,
  extractAllowedArtifacts,
  resolvePresentValue,
} from "../widgets";

export type CheckpointAnswers = Record<string, string | string[]>;

export interface CheckpointCardProps {
  runId: string;
  checkpoint: CheckpointState;
  onAnswered?: (
    nodeId: string,
    checkpointId: string,
    answer: string | CheckpointAnswers | Record<string, unknown>,
  ) => void;
}

const SINGLE_QUESTION_ID = "default";

const initialDraft: CheckpointDraft = { answers: {}, busy: false, error: null };

/** Questions of a checkpoint; rows without ``questions`` fall back to one ``default`` question. */
export function checkpointQuestions(
  checkpoint: CheckpointState,
): CheckpointQuestionState[] {
  if (checkpoint.questions && checkpoint.questions.length > 0) {
    return checkpoint.questions;
  }
  return [
    {
      id: SINGLE_QUESTION_ID,
      question: checkpoint.question,
      header: "",
      options: checkpoint.options ?? [],
      multi_select: false,
      allow_freeform: checkpoint.allow_freeform,
    },
  ];
}

function isBatch(questions: CheckpointQuestionState[]): boolean {
  return !(questions.length === 1 && questions[0].id === SINGLE_QUESTION_ID);
}

function resolveAnswer(
  q: CheckpointQuestionState,
  draft: CheckpointDraft["answers"][string] | undefined,
): string | string[] | null {
  const freeform = draft?.freeform.trim() ?? "";
  const selected = draft?.selected ?? [];
  if (q.multi_select) {
    const values = [...selected, ...(freeform ? [freeform] : [])];
    return values.length > 0 ? values : null;
  }
  if (freeform) return freeform;
  return selected[0] ?? null;
}

function inputSource(value: unknown): string {
  if (typeof value === "string" && /^\$[a-z][a-z0-9_]*\.\w+$/.test(value)) return `Output ${value}`;
  if (value && typeof value === "object" && Object.keys(value).length === 2 && "from_node" in value && "output" in value) {
    return `Output $${value.from_node}.${value.output}`;
  }
  const literal = typeof value === "string" && value.startsWith("$$") ? value.slice(1) : value;
  return `Literal ${displayValue(literal)}`;
}

export function CheckpointCard({
  runId,
  checkpoint,
  onAnswered,
}: CheckpointCardProps) {
  const formId = useId();
  const occurrenceKey =
    checkpoint.occurrence_id ?? `${checkpoint.node_id}.${checkpoint.checkpoint_id}`;
  const [{ answers: drafts, typed: typedDraft, fields: fieldErrors, busy: submitting, error }, update] =
    useRunActionDraft("checkpoint", occurrenceKey, initialDraft);

  if (checkpoint.answered_at !== null && checkpoint.answered_at !== undefined) {
    return null;
  }

  const questions = checkpointQuestions(checkpoint);
  const batch = isBatch(questions);
  const graphPatch = checkpoint.graph_patch;
  const typedRequest = checkpoint.typed;

  const resolved = questions.map((q) => resolveAnswer(q, drafts[q.id]));
  const complete = resolved.every((value) => value !== null);

  const updateDraft = (id: string, patch: Partial<CheckpointDraft["answers"][string]>) => {
    update(prev => ({
      ...prev,
      answers: {
        ...prev.answers,
        [id]: { ...(prev.answers[id] ?? { selected: [], freeform: "" }), ...patch },
      },
    }));
  };

  const submit = async (answer: string | CheckpointAnswers) => {
    if (submitting) return;
    update(prev => ({ ...prev, busy: true, error: null }));
    try {
      await answerCheckpoint(
        runId, checkpoint.node_id, checkpoint.checkpoint_id, answer, checkpoint.occurrence_id,
      );
      onAnswered?.(checkpoint.node_id, checkpoint.checkpoint_id, answer);
    } catch (err: unknown) {
      update(prev => ({ ...prev, busy: false, error: err instanceof Error ? err.message : String(err) }));
    }
  };

  const handleSubmit = () => {
    if (!complete) return;
    const answers = Object.fromEntries(questions.map((q, idx) => [
      q.id, resolved[idx] as string | string[],
    ]));
    void submit(batch ? answers : answers[SINGLE_QUESTION_ID] as string);
  };

  const testId = `checkpoint-card-${checkpoint.checkpoint_id}`;

  if (typedRequest) {
    const hasSuggestion =
      Object.hasOwn(typedRequest, "suggestion") &&
      typedRequest.suggestion !== null &&
      typedRequest.suggestion !== undefined;
    const resolvedTyped = resolvePresentValue({
      hasSaved: Boolean(typedDraft?.hasValue),
      savedValue: typedDraft?.value,
      hasDefault: hasSuggestion,
      defaultValue: typedRequest.suggestion,
    });
    const hasCandidate = resolvedTyped.hasValue || resolvedTyped.hasDefault;
    const widgetSpec =
      (typedRequest.widget as WidgetSpec | null | undefined) ?? null;
    const widgetId =
      typeof typedRequest.widget_id === "string"
        ? typedRequest.widget_id
        : (widgetSpec?.id ?? null);
    const context =
      typedRequest.context &&
      typeof typedRequest.context === "object" &&
      !Array.isArray(typedRequest.context)
        ? (typedRequest.context as Record<string, unknown>)
        : {};
    const artifacts = extractAllowedArtifacts(typedRequest.sources);
    const fieldErrorEntries = Object.entries(fieldErrors ?? {}).filter(([, msg]) => Boolean(msg));

    const handleTypedSubmit = async () => {
      if (submitting || !hasCandidate) return;
      const candidate = resolvedTyped.value;
      if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
        update((prev) => ({
          ...prev,
          error: "Enter a valid JSON record before submitting.",
          fields: {},
        }));
        return;
      }
      update((prev) => ({ ...prev, busy: true, error: null, fields: {} }));
      try {
        await answerTypedCheckpoint(
          runId,
          checkpoint.node_id,
          checkpoint.checkpoint_id,
          candidate as Record<string, unknown>,
          occurrenceKey,
        );
        onAnswered?.(
          checkpoint.node_id,
          checkpoint.checkpoint_id,
          candidate as Record<string, unknown>,
        );
      } catch (err: unknown) {
        update((prev) => ({
          ...prev,
          busy: false,
          error: err instanceof Error ? err.message : String(err),
          fields: err instanceof StageFormError ? err.fields : {},
        }));
      }
    };

    return (
      <form
        data-testid={testId}
        className="rounded p-3.5 space-y-3"
        style={{
          backgroundColor: "var(--bg-panel)",
          border: "1px solid var(--border-strong)",
          borderLeft: "4px solid var(--color-warning)",
        }}
        onSubmit={(e) => {
          e.preventDefault();
          void handleTypedSubmit();
        }}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 pb-2"
          style={{ borderBottom: "1px solid var(--border-subtle)" }}
        >
          <div className="flex items-center gap-2">
            <FeatherIcon
              name="help-circle"
              size={15}
              style={{ color: "var(--color-warning)" }}
            />
            <h3 className="text-xs font-bold uppercase tracking-wide">
              User Input Required (Checkpoint)
            </h3>
          </div>
          <div
            className="flex items-center gap-2 font-mono text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            <span>node: {checkpoint.node_id}</span>
            <span>&bull;</span>
            <span>id: {checkpoint.checkpoint_id}</span>
          </div>
        </div>

        {(error || fieldErrorEntries.length > 0) && (
          <div
            role="alert"
            className="rounded p-2 text-xs space-y-1"
            style={{
              border: "1px solid var(--color-error)",
              backgroundColor: "var(--bg-error-subtle)",
              color: "var(--color-status-failed)",
            }}
          >
            {error && <div>{error}</div>}
            {fieldErrorEntries.length > 0 && (
              <ul className="list-disc pl-4 font-mono text-[11px]">
                {fieldErrorEntries.map(([fieldPath, msg]) => (
                  <li key={fieldPath}>
                    {fieldPath}: {msg}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="space-y-2">
          <p className="text-sm font-semibold whitespace-pre-wrap [overflow-wrap:anywhere]">
            {checkpoint.question}
          </p>
          <TypedValueHost
            label={checkpoint.question || `${checkpoint.node_id}.${checkpoint.checkpoint_id}`}
            bindingId={`checkpoint:${occurrenceKey}`}
            valueType={{
              id: String(typedRequest.id ?? ""),
              version: Number(typedRequest.version ?? 1),
              json_schema:
                (typedRequest.json_schema as Record<string, unknown> | undefined) ?? null,
              example: hasSuggestion ? typedRequest.suggestion : undefined,
            }}
            widget={widgetSpec}
            widgetId={widgetId}
            resolvedValue={resolvedTyped}
            rawText={typedDraft?.raw}
            context={context}
            artifacts={artifacts}
            artifactGrantSource={{ runId, occurrenceId: occurrenceKey }}
            hostEditable={!submitting}
            onChange={(nextVal, raw) =>
              update((prev) => ({
                ...prev,
                error: null,
                fields: {},
                typed: { hasValue: nextVal !== undefined, value: nextVal, raw },
              }))
            }
            testId={`checkpoint-typed-${checkpoint.checkpoint_id}`}
          />
        </div>

        <button
          type="submit"
          data-testid={`btn-submit-typed-${checkpoint.checkpoint_id}`}
          disabled={submitting || !hasCandidate}
          className="control-button primary"
        >
          <span className="control-button-text">
            {submitting ? "Submitting..." : "Submit"}
          </span>
        </button>
      </form>
    );
  }

  if (graphPatch) {
    const addedEntries = Object.entries(graphPatch.add_nodes ?? {});
    const rewireEntries = Object.entries(graphPatch.rewire_inputs ?? {});
    const rewiredInputs = rewireEntries.flatMap(([nodeId, ports]) =>
      Object.entries(ports).map(([port, value]) => ({
        target: `${nodeId}.${port}`,
        value,
      })),
    );
    const retargets = graphPatch.retarget_stage_outputs ?? [];
    const nodeLabel = addedEntries.length === 1 ? "node" : "nodes";
    const inputLabel = rewiredInputs.length === 1 ? "input" : "inputs";

    return (
      <div
        data-testid={testId}
        className="rounded p-3.5 space-y-3"
        style={{
          backgroundColor: "var(--bg-panel)",
          border: "1px solid var(--border-strong)",
          borderLeft: "4px solid var(--color-primary)",
        }}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 pb-2"
          style={{ borderBottom: "1px solid var(--border-subtle)" }}
        >
          <div className="flex items-center gap-2">
            <FeatherIcon
              name="git-pull-request"
              size={15}
              style={{ color: "var(--color-primary)" }}
            />
            <h3 className="text-xs font-bold uppercase tracking-wide">
              Proposed Graph Patch (Confirm)
            </h3>
          </div>
          <div
            className="flex items-center gap-2 font-mono text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            <span>node: {checkpoint.node_id}</span>
            <span>&bull;</span>
            <span>id: {checkpoint.checkpoint_id}</span>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded p-2 text-xs"
            style={{
              border: "1px solid var(--color-error)",
              backgroundColor: "var(--bg-error-subtle)",
              color: "var(--color-status-failed)",
            }}
          >
            {error}
          </div>
        )}

        <div className="space-y-1 [overflow-wrap:anywhere]">
          <div
            className="text-[11px] font-bold uppercase tracking-wide"
            style={{ color: "var(--text-secondary)" }}
          >
            Reason
          </div>
          <MarkdownPreviewer content={graphPatch.reason} allowLinks={false} />
        </div>

        <details
          data-testid={`patch-diff-preview-${checkpoint.checkpoint_id}`}
          className="rounded p-2.5 text-xs"
          style={{
            backgroundColor: "var(--bg-canvas)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <summary className="cursor-pointer font-semibold">
            Graph changes ({addedEntries.length} {nodeLabel} added, {rewiredInputs.length} {inputLabel} rewired{retargets.length ? `, ${retargets.length} featured ${retargets.length === 1 ? "output" : "outputs"} retargeted` : ""})
          </summary>
          <div className="mt-2 space-y-2 font-mono [overflow-wrap:anywhere]">
            {addedEntries.length > 0 && (
              <div className="space-y-1">
                <div style={{ color: "var(--color-status-success)" }}>
                  + Add Nodes
                </div>
                {addedEntries.map(([nid, { op, inputs, ...spec }]) => (
                  <div
                    key={nid}
                    className="pl-2 py-0.5 rounded"
                    style={{ backgroundColor: "var(--bg-success-subtle)" }}
                  >
                    <span className="font-bold">+ {nid}</span> {String(op ?? "")}
                    {inputs && typeof inputs === "object" ? Object.entries(inputs).map(([port, value]) => (
                      <div key={port} className="whitespace-pre-wrap">{nid}.{port} ← {inputSource(value)}</div>
                    )) : null}
                    <pre className="whitespace-pre-wrap text-[var(--text-secondary)]">
                      {JSON.stringify(spec, null, 2)}
                    </pre>
                  </div>
                ))}
              </div>
            )}
            {retargets.length > 0 && (
              <div>
                <strong>Featured outputs</strong>
                {retargets.map(change => (
                  <div key={JSON.stringify([change.stage, change.from])}>{change.stage} · {change.from} → {change.to}</div>
                ))}
              </div>
            )}
            {rewiredInputs.length > 0 && (
              <div className="space-y-1">
                <div style={{ color: "var(--color-warning)" }}>
                  ~ Rewire Inputs
                </div>
                {rewiredInputs.map(({ target, value }) => (
                  <div
                    key={target}
                    className="pl-2 py-0.5 rounded whitespace-pre-wrap"
                    style={{ backgroundColor: "var(--bg-warning-subtle)" }}
                  >
                    <span className="font-bold">~ {target}</span> &larr;{" "}
                    {inputSource(value)}
                  </div>
                ))}
              </div>
            )}
          </div>
        </details>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            data-testid={`btn-approve-patch-${checkpoint.checkpoint_id}`}
            disabled={submitting}
            onClick={() => void submit("Approve Patch")}
            title="Approve and apply the proposed graph patch"
            className="control-button primary"
          >
            <FeatherIcon name="check" size={13} />
            <span className="control-button-text">
              {submitting ? "Applying..." : "Approve Patch"}
            </span>
          </button>
          {(!checkpoint.options || checkpoint.options.includes("Ignore")) && (
            <button
              type="button"
              data-testid={`btn-ignore-patch-${checkpoint.checkpoint_id}`}
              disabled={submitting}
              onClick={() => void submit("Ignore")}
              title="Ignore patch and continue without applying changes"
              className="control-button"
            >
              <FeatherIcon name="skip-forward" size={13} />
              <span className="control-button-text">Ignore</span>
            </button>
          )}
          <button
            type="button"
            data-testid={`btn-reject-patch-${checkpoint.checkpoint_id}`}
            disabled={submitting}
            onClick={() => void submit("Reject")}
            title="Reject patch and fail the run"
            className="control-button danger"
          >
            <FeatherIcon name="x" size={13} />
            <span className="control-button-text">Reject</span>
          </button>
        </div>
      </div>
    );
  }

  return (
    <form
      data-testid={testId}
      className="rounded p-3.5 space-y-3"
      style={{
        backgroundColor: "var(--bg-panel)",
        border: "1px solid var(--border-strong)",
        borderLeft: "4px solid var(--color-warning)",
      }}
      onSubmit={(e) => {
        e.preventDefault();
        handleSubmit();
      }}
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 pb-2"
        style={{ borderBottom: "1px solid var(--border-subtle)" }}
      >
        <div className="flex items-center gap-2">
          <FeatherIcon
            name="help-circle"
            size={15}
            style={{ color: "var(--color-warning)" }}
          />
          <h3 className="text-xs font-bold uppercase tracking-wide">
            User Input Required (Checkpoint)
          </h3>
        </div>
        <div
          className="flex items-center gap-2 font-mono text-xs"
          style={{ color: "var(--text-secondary)" }}
        >
          <span>node: {checkpoint.node_id}</span>
          <span>&bull;</span>
          <span>id: {checkpoint.checkpoint_id}</span>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded p-2 text-xs"
          style={{
            border: "1px solid var(--color-error)",
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
          }}
        >
          {error}
        </div>
      )}

      {questions.map((q) => {
        const draft = drafts[q.id];
        const groupName = `${formId}-${q.id}`;
        const hasOptions = q.options.length > 0;
        return (
          <fieldset
            key={q.id}
            data-testid={`checkpoint-question-${q.id}`}
            className="space-y-2"
            disabled={submitting}
          >
            {q.header && (
              <legend className="text-xs font-bold uppercase tracking-wide whitespace-pre-wrap [overflow-wrap:anywhere]">
                {q.header}
              </legend>
            )}
            <p className="text-sm font-semibold whitespace-pre-wrap [overflow-wrap:anywhere]">{q.question}</p>

            {hasOptions &&
              q.options.map((opt) => (
                <label
                  key={opt}
                  className="flex items-center gap-2 text-xs cursor-pointer"
                >
                  <input
                    type={q.multi_select ? "checkbox" : "radio"}
                    name={groupName}
                    value={opt}
                    checked={draft?.selected.includes(opt) ?? false}
                    onChange={(e) => {
                      const prev = draft?.selected ?? [];
                      if (q.multi_select) {
                        updateDraft(q.id, {
                          selected: e.target.checked
                            ? [...prev, opt]
                            : prev.filter((item) => item !== opt),
                        });
                      } else {
                        updateDraft(q.id, { selected: [opt], freeform: "" });
                      }
                    }}
                  />
                  <span className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{opt}</span>
                </label>
              ))}

            {(!hasOptions || q.allow_freeform) && (
              <input
                type="text"
                aria-label={
                  hasOptions ? `Other answer for ${q.id}` : `Answer for ${q.id}`
                }
                placeholder={hasOptions ? "Other..." : "Type your answer..."}
                value={draft?.freeform ?? ""}
                onChange={(e) =>
                  updateDraft(q.id, {
                    freeform: e.target.value,
                    ...(hasOptions && !q.multi_select && e.target.value
                      ? { selected: [] }
                      : {}),
                  })
                }
                className="w-full h-8 px-2.5 text-xs"
              />
            )}
          </fieldset>
        );
      })}

      <button
        type="submit"
        disabled={submitting || !complete}
        className="control-button primary"
      >
        <span className="control-button-text">
          {submitting ? "Submitting..." : "Submit Answers"}
        </span>
      </button>
    </form>
  );
}
