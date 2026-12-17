import { FeatherIcon } from "../components/FeatherIcon";

export function ArtifactViewerLink({ outputUrl, entryPath, label, className, raw = false }: {
  outputUrl: string;
  entryPath?: string;
  label?: string;
  className: string;
  raw?: boolean;
}) {
  const href = `${outputUrl}/${raw ? "raw" : "view"}${entryPath ? `?entry=${encodeURIComponent(entryPath)}` : ""}`;
  return (
    <a href={href} target="_blank" rel="noopener" className={className}
      aria-label={label ? `Open ${label} in new tab` : undefined}>
      <FeatherIcon name="external-link" size={13} /> Open in new tab
    </a>
  );
}
