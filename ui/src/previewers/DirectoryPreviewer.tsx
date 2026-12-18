import { useMemo, useRef, useState } from "react";
import { FeatherIcon } from "../components/FeatherIcon";
import { downloadUrl, entryUrl } from "./ArtifactFilePreview";
import { ArtifactViewerLink } from "./ArtifactViewerLink";
import { canOpenArtifactInViewer, canPreviewArtifact } from "./artifactTypes";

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

interface DirectoryPreviewerProps {
  manifest: DirectoryManifest;
  outputUrl: string;
  onOpen: (path: string, gallery: DirectoryManifestEntry[], trigger: HTMLButtonElement) => void;
}

function entryPreview(path: string, sizeBytes: number) {
  return canPreviewArtifact({ filename: path.split("/").at(-1), sizeBytes });
}

export function DirectoryPreviewer({ manifest, outputUrl, onOpen }: DirectoryPreviewerProps) {
  const [folder, setFolder] = useState("");
  const [filterText, setFilterText] = useState("");
  const [visibleCount, setVisibleCount] = useState(MAX_DIRECTORY_PREVIEW_ROWS);
  const searchRef = useRef<HTMLInputElement>(null);
  const sortedEntries = useMemo(
    () => [...manifest.entries].sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0),
    [manifest.entries],
  );
  const totalBytes = useMemo(
    () => sortedEntries.reduce((sum, entry) => sum + entry.size_bytes, 0),
    [sortedEntries],
  );
  const filter = filterText.trim().toLowerCase();
  const prefix = folder ? `${folder}/` : "";
  const { folders, files } = useMemo(() => {
    const folders = new Set<string>();
    const files = [];
    for (const entry of sortedEntries) {
      if (!entry.path.startsWith(prefix)) continue;
      const relativePath = entry.path.slice(prefix.length);
      if (filter) {
        if (relativePath.toLowerCase().includes(filter)) files.push(entry);
      } else {
        const separator = relativePath.indexOf("/");
        if (separator === -1) files.push(entry);
        else folders.add(relativePath.slice(0, separator));
      }
    }
    return { folders: [...folders].sort(), files };
  }, [sortedEntries, filter, prefix]);

  const visibleFolders = folders.slice(0, visibleCount);
  const visibleFiles = files.slice(0, Math.max(0, visibleCount - visibleFolders.length));
  const hiddenCount = folders.length + files.length - visibleFolders.length - visibleFiles.length;
  const parents = folder ? folder.split("/") : [];

  function openFolder(path: string) {
    setFolder(path);
    setVisibleCount(MAX_DIRECTORY_PREVIEW_ROWS);
    searchRef.current?.focus();
  }

  return (
    <div className="space-y-2.5" data-testid="directory-previewer">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span data-testid="directory-preview-summary" className="font-mono">
          {formatDirectorySummary(sortedEntries.length, totalBytes)}
        </span>
        {manifest.tree_sha256 && (
          <code data-testid="directory-preview-tree-sha" title={manifest.tree_sha256} className="text-[var(--text-secondary)]">
            {manifest.tree_sha256.slice(0, 12)}
          </code>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <nav aria-label="Directory path" className="flex min-w-0 flex-wrap items-center gap-1 [overflow-wrap:anywhere]">
          {["Root", ...parents].map((name, index) => {
            const path = parents.slice(0, index).join("/");
            return (
              <span key={path} className="inline-flex min-w-0 gap-1">
                {index > 0 && <span aria-hidden="true">/</span>}
                {path === folder ? <span aria-current="location">{name}</span> : (
                  <button type="button" className="underline" onClick={() => openFolder(path)}>{name}</button>
                )}
              </span>
            );
          })}
        </nav>
        {sortedEntries.length > 0 && (
          <input
            ref={searchRef}
            type="search"
            value={filterText}
            onChange={(event) => {
              setFilterText(event.target.value);
              setVisibleCount(MAX_DIRECTORY_PREVIEW_ROWS);
            }}
            placeholder="Filter paths..."
            aria-label="Filter directory paths"
            data-testid="directory-preview-filter"
            className="w-56 max-w-full rounded border border-[var(--border-default)] bg-[var(--bg-app)] px-2 py-1 font-mono"
          />
        )}
      </div>
      {sortedEntries.length === 0 ? (
        <p data-testid="directory-preview-empty" className="p-6 text-center text-xs">Empty directory (0 files)</p>
      ) : folders.length === 0 && files.length === 0 ? (
        <p data-testid="directory-preview-no-matches" className="p-6 text-center text-xs">
          No files match &ldquo;{filterText.trim()}&rdquo;.
        </p>
      ) : (
        <>
          <div className="overflow-x-auto rounded border border-[var(--border-subtle)] bg-[var(--bg-app)]">
            <table data-testid="directory-preview-table" className="w-full text-left text-xs font-mono">
              <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)]">
                <tr>
                  <th className="px-3 py-2">Path</th>
                  <th className="px-3 py-2 text-right">Size</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {visibleFolders.map(name => (
                  <tr key={name}>
                    <td className="px-3 py-1.5">
                      <button type="button" className="inline-flex items-center gap-2 text-left [overflow-wrap:anywhere] hover:underline"
                        onClick={() => openFolder(prefix + name)}>
                        <FeatherIcon name="folder" size={14} className="shrink-0" /> <span>{name}</span>
                      </button>
                    </td>
                    <td />
                  </tr>
                ))}
                {visibleFiles.map(entry => {
                  const name = entry.path.slice(prefix.length);
                  const guard = entryPreview(entry.path, entry.size_bytes);
                  return (
                    <tr key={entry.path}>
                      <td className="px-3 py-1.5 [overflow-wrap:anywhere]">
                        {guard.previewable ? (
                          <button type="button" className="text-left underline" onClick={event => {
                            const gallery = files.filter(file => entryPreview(file.path, file.size_bytes).previewable);
                            onOpen(entry.path, gallery, event.currentTarget);
                          }}>{name}</button>
                        ) : (
                          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                            <span>{name}</span>
                            <span className="text-[var(--text-secondary)]">{guard.reason}</span>
                            <a href={downloadUrl(entryUrl(outputUrl, entry.path))} download
                              className="underline" aria-label={`Download ${name}`}>
                              Download
                            </a>
                            {canOpenArtifactInViewer(undefined, name.split("/").at(-1)) && (
                              <ArtifactViewerLink outputUrl={outputUrl} entryPath={entry.path} label={name} raw
                                className="inline-flex items-center gap-1 underline" />
                            )}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-1.5 text-right whitespace-nowrap text-[var(--text-secondary)]">
                        {formatByteSize(entry.size_bytes)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {hiddenCount > 0 && (
            <button type="button" className="control-button" onClick={() => setVisibleCount(count => count + MAX_DIRECTORY_PREVIEW_ROWS)}>
              Show more
            </button>
          )}
        </>
      )}
    </div>
  );
}
