import { useId, type ReactNode, type FormEvent } from "react";
import type { StageInputField } from "../api/types.gen";
import { StageFormError } from "../api/client";
import { PortInput } from "./PortInput";

import { useRunActionDraft, type StageFormDraft } from "./runActionDrafts";

const initialDraft: StageFormDraft = { fields: {}, errors: {}, error: "", busy: false, uploadCount: 0 };

interface StageInputFormProps {
  fields: StageInputField[];
  existing?: Record<string, unknown>;
  action?: string;
  occurrenceId?: string;
  onSubmit?: (inputs: Record<string, unknown>) => Promise<void>;
  children?: ReactNode;
}

export function StageInputForm({
  fields, existing = {}, action, occurrenceId, onSubmit, children,
}: StageInputFormProps) {
  const formId = useId();
  const [{ fields: draft, errors, error, busy, uploadCount }, updateDraft] =
    useRunActionDraft("gate", occurrenceId, initialDraft);
  const labels = fields.map(field => field.label || field.name);
  const readOnly = !onSubmit;
  const disabled = readOnly || busy || uploadCount > 0;

  function change(key: string, value: unknown, raw?: string) {
    updateDraft(prev => ({
      ...prev,
      fields: { ...prev.fields, [key]: { value, raw } },
      errors: { ...prev.errors, [key]: "" },
    }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!onSubmit || busy || uploadCount) return;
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
    const valid = Object.keys(issues).length === 0;
    updateDraft(prev => ({ ...prev, errors: issues, busy: valid, error: "" }));
    if (!valid) return;
    try {
      await onSubmit(inputs);
    } catch (e) {
      updateDraft(prev => ({
        ...prev,
        errors: e instanceof StageFormError ? e.fields : prev.errors,
        error: e instanceof Error ? e.message : String(e),
        busy: false,
      }));
    }
  }

  const controls = fields.map((field, index) => {
    const key = field.ref.slice(1);
    let value = field.required ? undefined : field.default;
    if (key in existing) value = existing[key];
    if (draft[key]) value = draft[key].value;
    const inputId = `${formId}-${key}`;
    const freeText = field.type === "str" && !field.options;
    const label = labels[index];
    const duplicate = labels.indexOf(label) !== labels.lastIndexOf(label);
    const emptyState = value === "" ? "Empty text"
      : value === null ? "Null"
      : value === undefined && (readOnly || !field.required) ? "Unset"
      : undefined;
    return (
      <div key={key} className="space-y-1">
        <label htmlFor={inputId} className="text-xs font-semibold" title={key}>
          {label}{duplicate && <small> ({field.node_id})</small>}{field.required && " *"}
        </label>
        <PortInput
          id={inputId}
          port={field}
          value={value}
          rawText={draft[key]?.raw}
          readOnly={disabled}
          compact={readOnly && field.type === "bool" && !!emptyState}
          fileDropZone={!readOnly}
          allowListEditor={false}
          showPresets={false}
          onUploadChange={delta => updateDraft(prev => ({ ...prev, uploadCount: prev.uploadCount + delta }))}
          onUploadError={message => updateDraft(prev => ({ ...prev, errors: { ...prev.errors, [key]: message } }))}
          onChange={(next, raw) => change(key, freeText && raw === "" ? "" : next, raw)}
        />
        {emptyState && <p className="text-xs text-[var(--text-secondary)]">{emptyState}</p>}
        {!readOnly && field.nullable && value !== null && (
          <button type="button" disabled={disabled} className="control-button" onClick={() => change(key, null)}>
            Use null
          </button>
        )}
        {!readOnly && freeText && value == null && (
          <button type="button" disabled={disabled} className="control-button" onClick={() => change(key, "")}>
            Use empty text
          </button>
        )}
        {errors[key] && <p role="alert" className="text-xs">{errors[key]}</p>}
      </div>
    );
  });

  if (readOnly) return <div className="space-y-3">{controls}</div>;

  return (
    <form className="space-y-3" onSubmit={event => void submit(event)}>
      {controls}
      {uploadCount > 0 && <p role="status">Uploading stage files…</p>}
      {error && <p role="alert">{error}</p>}
      {children}
      <button type="submit" className="control-button primary" disabled={disabled}>{action}</button>
    </form>
  );
}
