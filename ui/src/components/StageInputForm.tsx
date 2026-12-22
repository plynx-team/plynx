import { useEffect, useId, useState, type FormEvent } from "react";
import type { StageInputField } from "../api/types.gen";
import { StageFormError } from "../api/client";
import { FeatherIcon } from "./FeatherIcon";
import { PortInput } from "./PortInput";
import { displayValue } from "../utils/displayValue";

import { useRunActionDraft, type StageFormDraft } from "./runActionDrafts";

const initialDraft: StageFormDraft = { fields: {}, errors: {}, error: "", busy: false, uploadCount: 0 };

interface StageInputFormProps {
  fields: StageInputField[];
  existing?: Record<string, unknown>;
  action?: string;
  formId?: string;
  occurrenceId?: string;
  onSubmit?: (inputs: Record<string, unknown>) => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean) => void;
}

export function StageInputForm({
  fields, existing = {}, action, formId, occurrenceId, onSubmit, onDirtyChange, onBusyChange,
}: StageInputFormProps) {
  const generatedId = useId();
  const id = formId ?? generatedId;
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
      const hasEdit = Object.hasOwn(draft, key) && draft[key].value !== undefined;
      if (hasEdit) {
        inputs[key] = draft[key].value;
        if (field.type === "json" && typeof draft[key].value === "string") {
          issues[key] = `Invalid JSON for ${field.label}`;
        }
      } else if (
        field.required && !field.has_preset &&
        (!Object.hasOwn(existing, key) || (field.uri_kind && draft[key]?.raw === ""))
      ) {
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

  const isPrimaryField = (field: StageInputField) => {
    const key = field.ref.slice(1);
    const baseline = field.has_preset ? field.preset : field.default;
    const hasNonDefaultExisting =
      key in existing &&
      JSON.stringify(existing[key]) !== JSON.stringify(baseline);
    return field.required || field.has_preset || hasNonDefaultExisting;
  };
  const canCollapseOptional =
    fields.length > 3 && fields.some(isPrimaryField);

  const renderField = (field: StageInputField, index: number) => {
    const key = field.ref.slice(1);
    const effectiveRequired = field.required && !field.has_preset;
    const effectiveDefault = field.has_preset ? field.preset : field.default;
    const effectivePort = field.has_preset
      ? { ...field, default: effectiveDefault, required: effectiveRequired }
      : field;
    const hasDraft = Object.hasOwn(draft, key) &&
      (draft[key].value !== undefined || Boolean(field.uri_kind && draft[key].raw === ""));
    const hasExisting = Object.hasOwn(existing, key);
    const hasSaved = hasDraft || hasExisting;
    const hasDefault = Boolean(field.has_preset) || (!field.required && field.default !== undefined);
    let value = hasDefault ? effectiveDefault : undefined;
    if (hasExisting) value = existing[key];
    if (hasDraft) value = draft[key].value;
    const inputId = `${id}-${key}`;
    const freeText = field.type === "str" && !field.uri_kind && !field.options;
    const label = labels[index];
    const duplicate = labels.indexOf(label) !== labels.lastIndexOf(label);
    const valueHint = typeof value === "string" && (!value || (readOnly && !value.trim())) ? displayValue(value)
      : value === null ? "Null"
      : value === undefined && (readOnly || !effectiveRequired) ? "Unset"
      : undefined;
    return (
      <div key={key} className="stage-field">
        <label id={`${inputId}-label`} htmlFor={inputId} className="stage-field-label" title={key}>
          {label}{duplicate && <> (<code>{field.node_id}</code>)</>}{effectiveRequired && " *"}
        </label>
        <div className="min-w-0 space-y-1">
          <PortInput
            id={inputId}
            port={effectivePort}
            value={value}
            hasValue={hasSaved}
            bindingId={`gate:${occurrenceId ?? "draft"}:${key}`}
            rawText={draft[key]?.raw}
            readOnly={disabled}
            compact={readOnly && field.type === "bool" && !!valueHint}
            labelledBy={`${inputId}-label`}
            fileDropZone={!readOnly}
            allowListEditor={false}
            showPresets={false}
            onUploadChange={delta => updateDraft(prev => ({ ...prev, uploadCount: prev.uploadCount + delta }))}
            onUploadError={message => updateDraft(prev => ({ ...prev, errors: { ...prev.errors, [key]: message } }))}
            onChange={(next, raw) => {
              if (raw === "" && freeText) change(key, "", raw);
              else if (raw === "" && field.uri_kind && field.nullable) change(key, null, raw);
              else change(key, next, raw);
            }}
          />
          {valueHint && <p className="text-xs text-[var(--text-secondary)]">{valueHint}</p>}
          {!readOnly && field.nullable && value !== null && (
            <button type="button" disabled={disabled} className="control-button" onClick={() => change(key, null)}>
              <FeatherIcon name="x-circle" size={12} />
              Clear parameter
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
  };

  const indexedFields = fields.map((field, index) => ({ field, index, key: field.ref.slice(1) }));
  const primaryEntries = canCollapseOptional
    ? indexedFields.filter(({ field }) => isPrimaryField(field))
    : indexedFields;
  const optionalEntries = canCollapseOptional
    ? indexedFields.filter(({ field }) => !isPrimaryField(field))
    : [];
  const primaryControls = primaryEntries.map(({ field, index }) => renderField(field, index));
  const optionalControls = optionalEntries.map(({ field, index }) => renderField(field, index));

  const hasOptionalDraft = optionalEntries.some(({ key }) => Boolean(draft[key]));
  const hasOptionalError = optionalEntries.some(({ key }) => Boolean(errors[key]));
  const [userOptionalOpen, setUserOptionalOpen] = useState<boolean | null>(null);
  const optionalOpen = hasOptionalError || (userOptionalOpen ?? hasOptionalDraft);

  const optionalSection = optionalControls.length > 0 && (
    <details
      data-testid="stage-optional-inputs"
      open={optionalOpen}
      onToggle={(event) => {
        if (event.target === event.currentTarget) {
          setUserOptionalOpen(event.currentTarget.open);
        }
      }}
    >
      <summary className="cursor-pointer py-1 text-xs text-[var(--text-secondary)]">
        Optional inputs ({optionalControls.length})
      </summary>
      <div className="stage-fields mt-1 divide-y divide-[var(--border-subtle)]">
        {optionalControls}
      </div>
    </details>
  );

  if (readOnly) {
    return (
      <div className="space-y-2">
        {primaryControls.length > 0 && (
          <div className="stage-fields divide-y divide-[var(--border-subtle)]">{primaryControls}</div>
        )}
        {optionalSection}
      </div>
    );
  }

  return (
    <form id={id} className="stage-input-form space-y-3" onSubmit={event => void submit(event)}>
      {primaryControls.length > 0 && (
        <div className="stage-fields divide-y divide-[var(--border-subtle)]">{primaryControls}</div>
      )}
      {optionalSection}
      {uploadCount > 0 && <p role="status">Uploading stage files…</p>}
      {error && <p role="alert">{error}</p>}
      {action && <button type="submit" className="control-button primary" disabled={disabled}>{action}</button>}
    </form>
  );
}
