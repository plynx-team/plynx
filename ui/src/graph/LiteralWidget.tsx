import type { InputPortSpec } from "../api/types.gen";
import { PortInput } from "../components/PortInput";

export interface LiteralWidgetProps {
  port: InputPortSpec;
  value: unknown;
  hasValue?: boolean;
  bindingId?: string;
  readOnly?: boolean;
  onChange: (value: unknown) => void;
  testIdPrefix?: string;
}

/** Thin wrapper delegating to the unified PortInput component. */
export function LiteralWidget({
  port,
  value,
  hasValue,
  bindingId,
  readOnly = false,
  onChange,
  testIdPrefix = "inspector-input",
}: LiteralWidgetProps) {
  return (
    <PortInput
      port={port}
      value={value}
      hasValue={hasValue}
      bindingId={bindingId}
      readOnly={readOnly}
      onChange={(nextVal) => onChange(nextVal)}
      testId={`${testIdPrefix}-${port.name}`}
      showPresets={true}
      allowListEditor={true}
    />
  );
}
