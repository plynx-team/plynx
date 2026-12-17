import { FeatherIcon } from "../components/FeatherIcon";

export function ArtifactViewerLink({ outputUrl, entryPath, label, className }: {
  outputUrl: string;
  entryPath?: string;
  label?: string;
  className: string;
}) {
  const href = `${outputUrl}/view${entryPath ? `?entry=${encodeURIComponent(entryPath)}` : ""}`;
  return (
    <a href={href} target="_blank" rel="noopener" className={className}
      aria-label={label ? `Open ${label} in new tab` : undefined}>
      <FeatherIcon name="external-link" size={13} /> Open in new tab
    </a>
  );
}
