import { useId } from "react";
import type { OpEntry, RunState, ValueTypeSpec, WidgetSpec } from "../api/types.gen";
import { displayValue } from "../utils/displayValue";
import { TypedValueHost } from "../widgets";
import type { RunStage } from "./runStages";

export function SubmittedStageInputs({
  run,
  stage,
  opsMap,
}: {
  run: RunState;
  stage: RunStage;
  opsMap?: Record<string, OpEntry>;
}) {
  const id = useId();
  const receipt = stage.decisions.filter(d => d.kind === "input" && d.outcome === "answered").at(-1);
  const gate = run.stage_gates?.[stage.id];
  const saved = receipt?.fields.length ? receipt.fields : gate?.kind === "input" ? gate.fields : [];
  const fields = new Map<
    string,
    {
      label: string;
      type?: string;
      value_type?: ValueTypeSpec | null;
      widget?: WidgetSpec | null;
    }
  >();
  for (const field of saved) fields.set(field.ref.slice(1), field);
  const known = run.run_inputs ?? {};
  const lookupPortMeta = (key: string) => {
    const [nodeId, portName] = key.split(".");
    const node = stage.nodes.find(n => n.id === nodeId);
    const opEntry = node?.spec ? opsMap?.[node.spec.op] : undefined;
    return opEntry?.inputs.find(inp => inp.name === portName);
  };
  if (!fields.size) {
    for (const field of stage.definition?.inputs ?? []) {
      const key = field.ref.slice(1);
      const portMeta = lookupPortMeta(key);
      fields.set(key, {
        label: field.label ?? field.ref.split(".")[1],
        type: portMeta?.type,
        value_type: portMeta?.value_type,
        widget: portMeta?.widget,
      });
    }
    for (const key of Object.keys(known)) {
      const [nodeId, port] = key.split(".");
      const node = stage.nodes.find(n => n.id === nodeId);
      if (node && !(port in (node.spec?.inputs ?? {})) && !fields.has(key)) {
        const portMeta = lookupPortMeta(key);
        fields.set(key, {
          label: port,
          type: portMeta?.type,
          value_type: portMeta?.value_type,
          widget: portMeta?.widget,
        });
      }
    }
  }
  if (!fields.size) return null;
  const answers = receipt?.answer && typeof receipt.answer === "object" ? receipt.answer as Record<string, unknown> : {};
  const labels = [...fields.values()].map(field => field.label);
  return <section aria-labelledby={id} className="space-y-2">
    <h3 id={id} className="text-[length:var(--font-size-sm)] font-semibold">Inputs</h3>
    <dl className="stage-fields divide-y divide-[var(--border-subtle)]">
      {[...fields].map(([key, field]) => {
        const hasPresentValue = Object.hasOwn(answers, key) || Object.hasOwn(known, key);
        const value = Object.hasOwn(answers, key) ? answers[key] : known[key];
        const source = receipt?.input_sources?.[key] ?? run.input_sources?.[key];
        const isDefault = source === "default";
        const isPreset = source === "preset";
        const recorded = !field.type
          ? run.recorded_ports?.find(p => p.direction === "input" && `${p.node_id}.${p.port}` === key)
          : undefined;
        const recordedKind =
          recorded?.value && typeof recorded.value === "object" && "kind" in recorded.value
            ? (recorded.value as Record<string, unknown>).kind
            : undefined;
        const isFile = field.type === "file" || field.type === "directory" ||
          recordedKind === "file" || recordedKind === "directory" ||
          (!field.type && typeof value === "string" && value.startsWith(".plynx/uploads/"));
        const shown = isFile && typeof value === "string" ? value.split(/[\\/]/).at(-1) : value;
        const rendered = displayValue(shown);
        const isClamped = !isFile && (rendered.includes("\n") || rendered.length > 160);
        return <div key={key} className="stage-field">
          <dt className="stage-field-label" title={key}>{field.label}{labels.indexOf(field.label) !== labels.lastIndexOf(field.label) && <> (<code>{key.split(".")[0]}</code>)</>}</dt>
          <dd className={`min-w-0 ${isDefault ? "text-[var(--text-secondary)]" : "text-[var(--text-primary)]"}`}>
            {field.value_type ? (
              <TypedValueHost
                label={field.label}
                bindingId={`submitted-in:${run.id}:${key}`}
                valueType={field.value_type}
                widget={field.widget}
                resolvedValue={{
                  value,
                  hasValue: hasPresentValue,
                  defaultValue: null,
                  hasDefault: false,
                }}
                hostEditable={false}
                testId={`submitted-input-typed-${key}`}
              />
            ) : isClamped ? (
              <div
                data-testid={`submitted-input-box-${key}`}
                className="max-h-16 overflow-y-auto whitespace-pre-wrap rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-2 py-1 font-mono text-[11px]"
              >
                {rendered}
              </div>
            ) : isFile ? (
              <code title={typeof value === "string" ? value : undefined}>{rendered}</code>
            ) : (
              <span className="whitespace-pre-wrap">{rendered}</span>
            )}
            {(isDefault || isPreset) && (
              <>
                <span className="sr-only"> · </span>
                <span className="ml-1.5 inline-block rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-1.5 py-0 text-[10px] leading-4 text-[var(--text-secondary)]">
                  {isDefault ? "default" : "preset"}
                </span>
              </>
            )}
          </dd>
        </div>;
      })}
    </dl>
  </section>;
}
