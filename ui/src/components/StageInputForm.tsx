import { useEffect, useId, type ReactNode, type FormEvent } from "react";
import type { StageInputField } from "../api/types.gen";
import { StageFormError } from "../api/client";
import { PortInput } from "./PortInput";
import { displayValue } from "./SubmittedStageInputs";

import { useRunActionDraft, type StageFormDraft } from "./runActionDrafts";

const initialDraft: StageFormDraft = { fields: {}, errors: {}, error: "", busy: false, uploadCount: 0 };

interface StageInputFormProps {
  fields: StageInputField[];
  existing?: Record<string, unknown>;
  action?: string;
  occurrenceId?: string;
  onSubmit?: (inputs: Record<string, unknown>) => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean) => void;
  children?: ReactNode;
}

export function StageInputForm({
  fields, existing = {}, action, occurrenceId, onSubmit, onDirtyChange, onBusyChange, children,
}: StageInputFormProps) {
  const formId = useId();
  const [{ fields: draft, errors, error, busy, uploadCount }, updateDraft] =
    useRunActionDraft("gate", occurrenceId, initialDraft);
  const labels = fields.map(field => field.label || field.name);
  const readOnly = !onSubmit;
  const isBusy = busy || uploadCount > 0;
  const disabled = readOnly || isBusy;
  const isDirty = Object.keys(draft).length > 0;

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    onBusyChange?.(isBusy);
  }, [isBusy, onBusyChange]);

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
    const valueHint = typeof value === "string" && (!value || (readOnly && !value.trim())) ? displayValue(value)
      : value === null ? "Null"
      : value === undefined && (readOnly || !field.required) ? "Unset"
      : undefined;
    return (
      <div key={key} className="stage-field">
        <label id={`${inputId}-label`} htmlFor={inputId} className="stage-field-label" title={key}>
          {label}{duplicate && <> (<code>{field.node_id}</code>)</>}{field.required && " *"}
        </label>
        <div className="min-w-0 space-y-1">
          <PortInput
            id={inputId}
            port={field}
            value={value}
            rawText={draft[key]?.raw}
            readOnly={disabled}
            compact={readOnly && field.type === "bool" && !!valueHint}
            labelledBy={`${inputId}-label`}
            fileDropZone={!readOnly}
            allowListEditor={false}
            showPresets={false}
            onUploadChange={delta => updateDraft(prev => ({ ...prev, uploadCount: prev.uploadCount + delta }))}
            onUploadError={message => updateDraft(prev => ({ ...prev, errors: { ...prev.errors, [key]: message } }))}
            onChange={(next, raw) => change(key, freeText && raw === "" ? "" : next, raw)}
          />
          {valueHint && <p className="text-xs text-[var(--text-secondary)]">{valueHint}</p>}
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
      </div>
    );
  });

  if (readOnly) return <div className="stage-fields space-y-2">{controls}</div>;

  return (
    <form className="stage-input-form space-y-3" onSubmit={event => void submit(event)}>
      {controls.length > 0 && <div className="stage-fields space-y-2">{controls}</div>}
      {uploadCount > 0 && <p role="status">Uploading stage files…</p>}
      {error && <p role="alert">{error}</p>}
      {children}
      <button type="submit" className="control-button primary" disabled={disabled}>{action}</button>
    </form>
  );
}
