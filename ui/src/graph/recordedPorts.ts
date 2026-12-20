import type { InputPortSpec, OutputPortSpec, RecordedPort, RunState } from "../api/types.gen";
import { displayValue } from "../utils/displayValue";
import { extractNodeRef } from "./types";

export function extractRecordedScalarValue(
  record?: RecordedPort,
): { present: boolean; value: unknown } {
  if (
    !record ||
    record.status === "unavailable" ||
    record.status === "never_produced" ||
    record.status === "cleaned_up"
  ) {
    return { present: false, value: undefined };
  }
  if (record.status === "submitted") {
    return { present: true, value: record.value };
  }
  const val = record.value;
  if (
    val &&
    typeof val === "object" &&
    "kind" in val &&
    (val as Record<string, unknown>).kind === "scalar" &&
    "value" in val
  ) {
    return { present: true, value: (val as Record<string, unknown>).value };
  }
  return { present: false, value: undefined };
}

export function describeRecordedPort(record?: RecordedPort): string {
  if (!record) return "Unavailable";
  const status = record.status.replaceAll("_", " ");
  if (record.status === "unavailable" || record.status === "never_produced") return status;
  let value = record.value;
  if (record.status !== "submitted" && value && typeof value === "object") {
    if ("kind" in value && value.kind === "scalar" && "value" in value) value = value.value;
    else if (record.status === "consumed" && "path" in value) value = value.path;
    else if ("sha256" in value) value = value.sha256;
    else if ("tree_sha256" in value) value = value.tree_sha256;
  }
  return `${status} · ${displayValue(value)}`;
}

export function recordedInputSource(run: RunState, record: RecordedPort, binding: unknown, agentConfig: boolean): string | undefined {
  const key = `${record.node_id}.${record.port}`;
  if (agentConfig && record.status === "consumed") return "resolved agent configuration";
  if (Object.hasOwn(run.run_inputs ?? {}, key)) return run.input_sources?.[key] ?? "run input";
  if (!run.workflow_snapshot) return undefined;
  const ref = extractNodeRef(binding);
  if (ref) return `$${ref.from_node}.${ref.output}`;
  if (binding !== undefined) return "workflow literal";
  if (record.status === "consumed" && run.workflow_snapshot.nodes?.[record.node_id]) return "default";
}

// A pack can remove a port after a run. Keep its recorded value accessible.
export function includeRecordedPorts(
  ports: { inputs: InputPortSpec[]; outputs: OutputPortSpec[] },
  records: RecordedPort[],
) {
  for (const record of records) {
    const value = record.value;
    const kind = value && typeof value === "object" && "kind" in value ? value.kind : null;
    const scalarType = kind === "scalar" && value && typeof value === "object" && "value" in value
      ? typeof value.value : undefined;
    const type = kind === "file" || kind === "directory" ? kind : "json";
    if (record.direction === "input" && !ports.inputs.some(p => p.name === record.port)) {
      ports.inputs.push({name: record.port, type, default: null, required: false, nullable: true});
    } else if (record.direction === "output") {
      const existing = ports.outputs.findIndex(p => p.name === record.port);
      const media = value && typeof value === "object" && "media" in value && typeof value.media === "string"
        ? value.media : null;
      const recorded: OutputPortSpec = {name: record.port, type, media};
      if (existing < 0) {
        ports.outputs.push(recorded);
      } else if (kind) {
        const declaredType = ports.outputs[existing].type;
        // Scalar manifests omit media. Keep the declared metadata for matching values.
        const matchesScalar =
          (scalarType === "string" && declaredType === "str") ||
          (scalarType === "number" && (declaredType === "int" || declaredType === "float")) ||
          (scalarType === "boolean" && declaredType === "bool") ||
          (scalarType === "object" && declaredType === "json");
        if (!matchesScalar) ports.outputs[existing] = recorded;
      }
    }
  }
}
