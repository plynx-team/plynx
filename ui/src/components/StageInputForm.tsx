import { useState, type ReactNode, type FormEvent } from "react";
import type { StageInputField } from "../api/types.gen";
import { StageFormError } from "../api/client";
import { PortInput } from "./PortInput";

type Draft = { value: unknown; raw?: string };

interface StageInputFormProps {
  fields: StageInputField[];
  existing?: Record<string, unknown>;
  action: string;
  onSubmit: (inputs: Record<string, unknown>) => Promise<void>;
  children?: ReactNode;
}

export function StageInputForm({
  fields, existing = {}, action, onSubmit, children,
}: StageInputFormProps) {
  const [draft, setDraft] = useState<Record<string, Draft>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [uploadCount, setUploadCount] = useState(0);

  function change(key: string, value: unknown, raw?: string) {
    setDraft(prev => ({ ...prev, [key]: { value, raw } }));
    setErrors(prev => ({ ...prev, [key]: "" }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || uploadCount) return;
    const inputs: Record<string, unknown> = {};
    const issues: Record<string, string> = {};
    for (const field of fields) {
      const key = field.ref.slice(1);
      const edit = draft[key];
      if (edit?.value !== undefined) {
        inputs[key] = edit.value;
        if (field.type === "json" && typeof edit.value === "string") {
          issues[key] = `Invalid JSON for ${field.label}`;
        }
      } else if (field.required && !(key in existing)) {
        if (field.type === "bool") inputs[key] = false;
        else issues[key] = `${field.label} is required`;
      }
    }
    setErrors(issues);
    if (Object.keys(issues).length) return;
    setBusy(true);
    setError("");
    try {
      await onSubmit(inputs);
    } catch (e) {
      if (e instanceof StageFormError) setErrors(e.fields);
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <form className="space-y-3" onSubmit={event => void submit(event)}>
      {fields.map(field => {
        const key = field.ref.slice(1);
        let value = field.required ? undefined : field.default;
        if (key in existing) value = existing[key];
        if (draft[key]) value = draft[key].value;
        const freeText = field.type === "str" && !field.options;
        return (
          <div key={key} className="space-y-1">
            <label htmlFor={`input-${key}`} className="text-xs font-semibold">
              {field.label}{field.required && " *"} <small>({key})</small>
            </label>
            <PortInput
              id={`input-${key}`}
              port={field}
              value={value}
              rawText={draft[key]?.raw}
              readOnly={busy}
              fileDropZone
              allowListEditor={false}
              showPresets={false}
              onUploadChange={delta => setUploadCount(n => n + delta)}
              onChange={(next, raw) => change(key, freeText && raw === "" ? "" : next, raw)}
            />
            {field.nullable && (
              <button type="button" disabled={busy} className="control-button" onClick={() => change(key, null)}>
                {value === null ? "Null selected" : "Use null"}
              </button>
            )}
            {freeText && value == null && (
              <button type="button" disabled={busy} className="control-button" onClick={() => change(key, "")}>
                Use empty text
              </button>
            )}
            {errors[key] && <p role="alert" className="text-xs">{errors[key]}</p>}
          </div>
        );
      })}
      {error && <p role="alert">{error}</p>}
      {children}
      <button type="submit" className="control-button primary" disabled={busy || uploadCount > 0}>{action}</button>
    </form>
  );
}
