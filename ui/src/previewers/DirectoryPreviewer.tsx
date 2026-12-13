import { useMemo, useState } from "react";

export const MAX_DIRECTORY_ZIP_BYTES = 200 * 1024 * 1024;
export const MAX_DIRECTORY_PREVIEW_ROWS = 200;

export interface DirectoryManifestEntry {
  path: string;
  sha256: string;
  size_bytes: number;
}

export interface DirectoryManifest {
  kind: "directory";
  tree_sha256: string;
  entries: DirectoryManifestEntry[];
}

export interface DirectorySummary {
  entryCount: number;
  totalBytes: number;
  treeSha256?: string;
}

export function formatByteSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let unitIdx = 0;
  while (value >= 1024 && unitIdx < units.length - 1) {
    value /= 1024;
    unitIdx += 1;
  }
  if (unitIdx === 0) return `${Math.round(value)} B`;
  const rounded = value >= 100 ? Math.round(value) : Number(value.toFixed(1));
  return `${rounded} ${units[unitIdx]}`;
}

export function formatDirectorySummary(
  entryCount: number,
  totalBytes: number,
): string {
  const unit = entryCount === 1 ? "file" : "files";
  return `${entryCount} ${unit} · ${formatByteSize(totalBytes)}`;
}

export function parseDirectoryManifest(raw: unknown): DirectoryManifest | null {
  let obj: unknown = raw;
  if (typeof raw === "string") {
    try {
      obj = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
  const record = obj as Record<string, unknown>;
  if (record.kind !== "directory" || !Array.isArray(record.entries)) return null;

  const entries: DirectoryManifestEntry[] = [];
  for (const item of record.entries) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    const entry = item as Record<string, unknown>;
    if (typeof entry.path !== "string" || typeof entry.size_bytes !== "number") {
      return null;
    }
    entries.push({
      path: entry.path,
      sha256: typeof entry.sha256 === "string" ? entry.sha256 : "",
      size_bytes: entry.size_bytes,
    });
  }

  return {
    kind: "directory",
    tree_sha256:
      typeof record.tree_sha256 === "string" ? record.tree_sha256 : "",
    entries,
  };
}

export function summarizeDirectoryValue(value: unknown): DirectorySummary | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  if (record.kind !== "directory" || !Array.isArray(record.entries)) return null;
  let totalBytes = 0;
  for (const item of record.entries) {
    if (item && typeof item === "object" && !Array.isArray(item)) {
      const size = (item as Record<string, unknown>).size_bytes;
      if (typeof size === "number" && Number.isFinite(size) && size > 0) {
        totalBytes += size;
      }
    }
  }
  return {
    entryCount: record.entries.length,
    totalBytes,
    treeSha256:
      typeof record.tree_sha256 === "string" ? record.tree_sha256 : undefined,
  };
}

export interface DirectoryPreviewerProps {
  manifest: DirectoryManifest;
  maxRows?: number;
}

export function DirectoryPreviewer({
  manifest,
  maxRows = MAX_DIRECTORY_PREVIEW_ROWS,
}: DirectoryPreviewerProps) {
  const [filterText, setFilterText] = useState("");

  const sortedEntries = useMemo(
    () =>
      [...manifest.entries].sort((a, b) =>
        a.path < b.path ? -1 : a.path > b.path ? 1 : 0,
      ),
    [manifest.entries],
  );

  const totalBytes = useMemo(
    () => sortedEntries.reduce((sum, entry) => sum + entry.size_bytes, 0),
    [sortedEntries],
  );

  const normalizedFilter = filterText.trim().toLowerCase();
  const filteredEntries = useMemo(() => {
    if (!normalizedFilter) return sortedEntries;
    return sortedEntries.filter((entry) =>
      entry.path.toLowerCase().includes(normalizedFilter),
    );
  }, [sortedEntries, normalizedFilter]);

  const visibleEntries = filteredEntries.slice(0, maxRows);
  const hiddenCount = filteredEntries.length - visibleEntries.length;
  const totalCount = sortedEntries.length;

  return (
    <div className="space-y-2.5" data-testid="directory-previewer">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span
            data-testid="directory-preview-summary"
            className="font-mono text-[var(--text-primary)]"
          >
            {formatDirectorySummary(totalCount, totalBytes)}
          </span>
          {manifest.tree_sha256 && (
            <code
              data-testid="directory-preview-tree-sha"
              title={manifest.tree_sha256}
              className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-1.5 py-0.5 text-[11px] font-mono text-[var(--text-secondary)]"
            >
              {manifest.tree_sha256.slice(0, 12)}
            </code>
          )}
        </div>
        {totalCount > 10 && (
          <input
            type="search"
            value={filterText}
            onChange={(event) => setFilterText(event.target.value)}
            placeholder="Filter paths..."
            aria-label="Filter directory paths"
            data-testid="directory-preview-filter"
            className="w-56 max-w-full rounded border border-[var(--border-default)] bg-[var(--bg-app)] px-2 py-1 text-xs font-mono text-[var(--text-primary)] placeholder:text-[var(--text-tertiary)]"
          />
        )}
      </div>

      {totalCount === 0 ? (
        <div
          data-testid="directory-preview-empty"
          className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] p-6 text-center text-xs text-[var(--text-secondary)]"
        >
          Empty directory (0 files)
        </div>
      ) : visibleEntries.length === 0 ? (
        <div
          data-testid="directory-preview-no-matches"
          className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] p-6 text-center text-xs text-[var(--text-secondary)]"
        >
          No files match &ldquo;{filterText.trim()}&rdquo;.
        </div>
      ) : (
        <>
          <div className="overflow-x-auto rounded border border-[var(--border-subtle)] bg-[var(--bg-app)]">
            <table
              data-testid="directory-preview-table"
              className="w-full text-left text-xs font-mono text-[var(--text-primary)]"
            >
              <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] text-[var(--text-secondary)] font-semibold uppercase tracking-wider">
                <tr>
                  <th className="px-3 py-2 border-r border-[var(--border-subtle)]">
                    Path
                  </th>
                  <th className="px-3 py-2 text-right w-28 whitespace-nowrap">
                    Size
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {visibleEntries.map((entry, idx) => (
                  <tr
                    key={entry.path}
                    className={
                      idx % 2 === 0
                        ? "bg-[var(--bg-app)] hover:bg-[var(--bg-panel-secondary)]"
                        : "bg-[var(--bg-canvas)] hover:bg-[var(--bg-panel-secondary)]"
                    }
                  >
                    <td className="px-3 py-1.5 border-r border-[var(--border-subtle)] [overflow-wrap:anywhere]">
                      {entry.path}
                    </td>
                    <td className="px-3 py-1.5 text-right whitespace-nowrap text-[var(--text-secondary)]">
                      {formatByteSize(entry.size_bytes)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {hiddenCount > 0 && (
            <p
              data-testid="directory-preview-truncated"
              className="text-[11px] text-[var(--text-tertiary)] text-center font-mono"
            >
              + {hiddenCount} more {hiddenCount === 1 ? "file" : "files"} not
              shown (all {totalCount} {totalCount === 1 ? "file is" : "files are"}{" "}
              included in .zip download)
            </p>
          )}
        </>
      )}
    </div>
  );
}
