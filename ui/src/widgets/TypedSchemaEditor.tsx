import { useEffect, useState } from "react";
import { displayValue } from "../utils/displayValue";
import { summarizeTypedValue, type ResolvedTypedValue } from "./protocol";

interface PrimitiveFieldSpec {
  name: string;
  type: "integer" | "number" | "string" | "boolean";
}

function extractFlatPrimitiveSchema(
  schema: Record<string, unknown> | null | undefined,
): PrimitiveFieldSpec[] | null {
  if (!schema || schema.type !== "object") return null;
  const props = schema.properties;
  if (!props || typeof props !== "object" || Array.isArray(props)) return null;
  const entries = Object.entries(props as Record<string, unknown>);
  if (entries.length === 0) return null;
  const specs: PrimitiveFieldSpec[] = [];
  for (const [name, propSchema] of entries) {
    if (!propSchema || typeof propSchema !== "object") return null;
    const t = (propSchema as Record<string, unknown>).type;
    if (t === "integer" || t === "number" || t === "string" || t === "boolean") {
      specs.push({ name, type: t });
    } else {
      return null;
    }
  }
  return specs;
}

function buildSeedRecord(
  fields: PrimitiveFieldSpec[],
  resolvedValue: ResolvedTypedValue,
  example: unknown,
): Record<string, unknown> {
  const source =
    (resolvedValue.value &&
    typeof resolvedValue.value === "object" &&
    !Array.isArray(resolvedValue.value)
      ? (resolvedValue.value as Record<string, unknown>)
      : null) ??
    (resolvedValue.defaultValue &&
    typeof resolvedValue.defaultValue === "object" &&
    !Array.isArray(resolvedValue.defaultValue)
      ? (resolvedValue.defaultValue as Record<string, unknown>)
      : null) ??
    (example && typeof example === "object" && !Array.isArray(example)
      ? (example as Record<string, unknown>)
      : {});
  const seeded: Record<string, unknown> = {};
  for (const field of fields) {
    if (Object.hasOwn(source, field.name) && source[field.name] !== undefined) {
      seeded[field.name] = source[field.name];
    } else if (field.type === "integer" || field.type === "number") {
      seeded[field.name] = 0;
    } else if (field.type === "boolean") {
      seeded[field.name] = false;
    } else {
      seeded[field.name] = "";
    }
  }
  return seeded;
}

export interface TypedSchemaEditorProps {
  schema?: Record<string, unknown> | null;
  example?: unknown;
  resolvedValue: ResolvedTypedValue;
  rawText?: string;
  editable: boolean;
  compact?: boolean;
  fallbackReason?: string | null;
  onChange?: (nextValue: unknown, rawText?: string) => void;
  testId?: string;
}

export function TypedSchemaEditor({
  schema,
  example,
  resolvedValue,
  rawText,
  editable,
  compact = false,
  fallbackReason,
  onChange,
  testId = "typed-schema-editor",
}: TypedSchemaEditorProps) {
  const flatFields = extractFlatPrimitiveSchema(schema);
  const isPresent = resolvedValue.hasValue || resolvedValue.hasDefault;
  const currentValue = resolvedValue.value;

  const [mode, setMode] = useState<"fields" | "json">(() =>
    flatFields && typeof currentValue !== "string" ? "fields" : "json",
  );
  const [numericDrafts, setNumericDrafts] = useState<Record<string, string>>({});
  const [jsonText, setJsonText] = useState<string>(() => {
    if (rawText !== undefined) return rawText;
    if (isPresent && currentValue !== undefined) {
      return typeof currentValue === "string"
        ? currentValue
        : JSON.stringify(currentValue, null, 2);
    }
    if (example !== undefined && example !== null) {
      return JSON.stringify(example, null, 2);
    }
    return "";
  });
  const [jsonError, setJsonError] = useState<string | null>(null);

  useEffect(() => {
    if (rawText !== undefined) {
      setJsonText(rawText);
      return;
    }
    if (isPresent && currentValue !== undefined) {
      setJsonText(
        typeof currentValue === "string"
          ? currentValue
          : JSON.stringify(currentValue, null, 2),
      );
      setJsonError(null);
    } else if (!isPresent) {
      setJsonText(
        example !== undefined && example !== null
          ? JSON.stringify(example, null, 2)
          : "",
      );
      setJsonError(null);
    }
  }, [isPresent, currentValue, rawText, example]);

  if (!editable) {
    const summary = summarizeTypedValue(currentValue, isPresent);
    const hasNested =
      isPresent &&
      currentValue !== null &&
      typeof currentValue === "object" &&
      !flatFields;
    return (
      <div
        data-testid={`${testId}-readonly`}
        className="rounded border px-2.5 py-1.5 text-xs"
        style={{
          borderColor: "var(--border-subtle)",
          backgroundColor: "var(--bg-panel-secondary)",
          color: isPresent ? "var(--text-primary)" : "var(--text-secondary)",
        }}
      >
        {hasNested ? (
          <pre className="max-h-28 overflow-auto whitespace-pre-wrap font-mono text-[11px]">
            {JSON.stringify(currentValue, null, 2)}
          </pre>
        ) : flatFields &&
          isPresent &&
          currentValue &&
          typeof currentValue === "object" &&
          !Array.isArray(currentValue) ? (
          <dl className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px]">
            {flatFields.map((f) => (
              <div key={f.name} className="inline-flex items-center gap-1">
                <dt style={{ color: "var(--text-secondary)" }}>{f.name}:</dt>
                <dd>{displayValue((currentValue as Record<string, unknown>)[f.name])}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <span className="font-mono text-[11px]">{summary}</span>
        )}
      </div>
    );
  }

  if (flatFields && mode === "fields" && typeof currentValue !== "string") {
    const record = buildSeedRecord(flatFields, resolvedValue, example);
    return (
      <div
        data-testid={testId}
        className="space-y-1.5 rounded border p-2"
        style={{
          borderColor: "var(--border-default)",
          backgroundColor: "var(--bg-panel-secondary)",
        }}
      >
        <div className="flex items-center justify-between gap-2 text-[10px]">
          <span
            style={{ color: "var(--text-tertiary)" }}
            title={fallbackReason ?? undefined}
          >
            {fallbackReason ? "Schema editor (widget fallback)" : "Schema fields"}
          </span>
          <button
            type="button"
            data-testid={`${testId}-mode-toggle`}
            onClick={() => setMode("json")}
            className="hover:underline"
            style={{ color: "var(--text-secondary)" }}
          >
            Raw JSON
          </button>
        </div>
        <div
          className={
            compact
              ? "grid grid-cols-1 gap-1"
              : "grid grid-cols-[repeat(auto-fit,minmax(88px,1fr))] gap-1.5"
          }
        >
          {flatFields.map((field) => {
            const fieldVal = record[field.name];
            if (field.type === "boolean") {
              return (
                <label
                  key={field.name}
                  className="flex items-center gap-1.5 text-xs"
                >
                  <input
                    type="checkbox"
                    aria-label={field.name}
                    data-testid={`${testId}-field-${field.name}`}
                    checked={Boolean(fieldVal)}
                    onChange={(e) => {
                      const next = { ...record, [field.name]: e.target.checked };
                      onChange?.(next, JSON.stringify(next, null, 2));
                    }}
                  />
                  <span className="font-mono text-[11px]">{field.name}</span>
                </label>
              );
            }
            const isNumeric = field.type === "integer" || field.type === "number";
            return (
              <label key={field.name} className="flex flex-col gap-0.5 text-[11px]">
                <span
                  className="font-mono"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {field.name}
                </span>
                <input
                  type={isNumeric ? "number" : "text"}
                  aria-label={field.name}
                  data-testid={`${testId}-field-${field.name}`}
                  step={field.type === "integer" ? "1" : isNumeric ? "any" : undefined}
                  value={
                    isNumeric && Object.hasOwn(numericDrafts, field.name)
                      ? numericDrafts[field.name]
                      : fieldVal === undefined || fieldVal === null
                        ? ""
                        : String(fieldVal)
                  }
                  onChange={(e) => {
                    const raw = e.target.value;
                    if (isNumeric) {
                      if (raw.trim() === "" || raw === "-") {
                        setNumericDrafts((prev) => ({ ...prev, [field.name]: raw }));
                        return;
                      }
                      const parsed = Number(raw);
                      if (
                        !Number.isFinite(parsed) ||
                        (field.type === "integer" && !Number.isInteger(parsed))
                      ) {
                        setNumericDrafts((prev) => ({ ...prev, [field.name]: raw }));
                        return;
                      }
                      setNumericDrafts((prev) => {
                        if (!Object.hasOwn(prev, field.name)) return prev;
                        const copy = { ...prev };
                        delete copy[field.name];
                        return copy;
                      });
                      const next = { ...record, [field.name]: parsed };
                      onChange?.(next, JSON.stringify(next, null, 2));
                    } else {
                      const next = { ...record, [field.name]: raw };
                      onChange?.(next, JSON.stringify(next, null, 2));
                    }
                  }}
                  onBlur={() => {
                    if (!isNumeric || !Object.hasOwn(numericDrafts, field.name)) return;
                    setNumericDrafts((prev) => {
                      const copy = { ...prev };
                      delete copy[field.name];
                      return copy;
                    });
                  }}
                  className="w-full px-1.5 py-1 font-mono text-xs"
                />
              </label>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div data-testid={testId} className="space-y-1 w-full">
      <div
        className="flex items-center justify-between text-[10px]"
        style={{ color: "var(--text-tertiary)" }}
      >
        <span>
          {fallbackReason ? "JSON editor (widget fallback)" : "Typed JSON"}
        </span>
        {flatFields && (
          <button
            type="button"
            data-testid={`${testId}-mode-toggle`}
            onClick={() => {
              if (typeof currentValue === "string") {
                try {
                  const parsed: unknown = JSON.parse(currentValue);
                  if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                    onChange?.(parsed, JSON.stringify(parsed, null, 2));
                    setJsonError(null);
                    setMode("fields");
                  }
                } catch {
                  // Stay in JSON mode until valid syntax
                }
              } else {
                setMode("fields");
              }
            }}
            className="hover:underline"
            style={{ color: "var(--text-secondary)" }}
          >
            Schema fields
          </button>
        )}
      </div>
      <textarea
        data-testid={`${testId}-textarea`}
        rows={compact ? 2 : 3}
        placeholder="Enter JSON record..."
        value={jsonText}
        onChange={(e) => {
          const raw = e.target.value;
          setJsonText(raw);
          if (raw.trim() === "") {
            setJsonError(null);
            onChange?.(undefined, "");
            return;
          }
          try {
            const parsed: unknown = JSON.parse(raw);
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
              setJsonError("Expected a JSON object");
              onChange?.(raw, raw);
              return;
            }
            setJsonError(null);
            onChange?.(parsed, raw);
          } catch {
            setJsonError("Invalid JSON syntax");
            onChange?.(raw, raw);
          }
        }}
        className={
          compact
            ? "comfy-widget-textarea font-mono"
            : "w-full p-2 font-mono text-xs"
        }
      />
      {jsonError && (
        <p className="text-[10px]" style={{ color: "var(--color-error)" }}>
          {jsonError}
        </p>
      )}
    </div>
  );
}
