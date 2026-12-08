export function displayValue(value: unknown): string {
  if (value === "") return "Empty text";
  if (typeof value === "string" && /^ +$/.test(value)) {
    return `${value.length} ${value.length === 1 ? "space" : "spaces"}`;
  }
  if (typeof value === "string" && value.trim()) return value;
  return JSON.stringify(value) ?? "Unavailable";
}
