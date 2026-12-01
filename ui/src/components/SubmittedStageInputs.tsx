import { useId } from "react";
import type { RunState } from "../api/types.gen";
import type { RunStage } from "./runStages";

export function displayValue(value: unknown): string {
  if (value === "") return "Empty text";
  if (typeof value === "string") return value.trim() ? value : JSON.stringify(value);
  return JSON.stringify(value) ?? "Unavailable";
}

export function SubmittedStageInputs({ run, stage }: { run: RunState; stage: RunStage }) {
  const id = useId();
  const receipt = stage.decisions.filter(d => d.kind === "input" && d.outcome === "answered").at(-1);
  const gate = run.stage_gates?.[stage.id];
  const saved = receipt?.fields.length ? receipt.fields : gate?.kind === "input" ? gate.fields : [];
  const fields = new Map<string, { label: string; type?: string }>();
  for (const field of saved) fields.set(field.ref.slice(1), field);
  const known = run.run_inputs ?? {};
  if (!fields.size) {
    for (const field of stage.definition?.inputs ?? []) {
      fields.set(field.ref.slice(1), { label: field.label ?? field.ref.split(".")[1] });
    }
    for (const key of Object.keys(known)) {
      const [nodeId, port] = key.split(".");
      const node = stage.nodes.find(n => n.id === nodeId);
      if (node && !(port in (node.spec?.inputs ?? {})) && !fields.has(key)) fields.set(key, { label: port });
    }
  }
  if (!fields.size) return null;
  const answers = receipt?.answer && typeof receipt.answer === "object" ? receipt.answer as Record<string, unknown> : {};
  const labels = [...fields.values()].map(field => field.label);
  return <section aria-labelledby={id} className="space-y-2">
    <h3 id={id} className="text-sm font-semibold">Inputs</h3>
    <dl className="space-y-2 [overflow-wrap:anywhere]">
      {[...fields].map(([key, field]) => {
        const value = Object.hasOwn(answers, key) ? answers[key] : known[key];
        const source = receipt?.input_sources?.[key] ?? run.input_sources?.[key];
        const isFile = field.type === "file" || field.type === "directory" ||
          (!field.type && typeof value === "string" && value.startsWith(".plynx/uploads/"));
        const shown = isFile && typeof value === "string" ? value.split(/[\\/]/).at(-1) : value;
        return <div key={key}>
          <dt className="font-semibold" title={key}>{field.label}{labels.indexOf(field.label) !== labels.lastIndexOf(field.label) && ` (${key.split(".")[0]})`}</dt>
          <dd className="whitespace-pre-wrap">{displayValue(shown)}{source === "default" && <small> · default</small>}</dd>
        </div>;
      })}
    </dl>
  </section>;
}
