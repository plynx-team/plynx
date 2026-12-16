import { useEffect, useState } from "react";
import { FeatherIcon } from "../components/FeatherIcon";
import { CsvPreviewer } from "./CsvPreviewer";
import { HtmlPreviewer } from "./HtmlPreviewer";
import { ImagePreviewer } from "./ImagePreviewer";
import { JsonPreviewer } from "./JsonPreviewer";
import { MarkdownPreviewer } from "./MarkdownPreviewer";
import { PdfPreviewer } from "./PdfPreviewer";
import { TextPreviewer } from "./TextPreviewer";
import { canPreviewArtifact, detectPreviewKind, unwrapScalarOutput } from "./artifactTypes";

export interface PreviewArtifact {
  title: string;
  url: string;
  mediaType?: string | null;
  filename?: string;
  sizeBytes?: number;
  outputKind?: string;
  initialContent?: string;
  entryPath?: string;
  outputUrl?: string;
}

export function entryUrl(outputUrl: string, path: string): string {
  return `${outputUrl}/entries/${path.split("/").map(encodeURIComponent).join("/")}`;
}

export function downloadUrl(url: string): string {
  return `${url}${url.includes("?") ? "&" : "?"}download=1`;
}

type PreviewLoad = { content: string; mediaType?: string } | { error: string } | { reason: string };

export function useArtifactContent(artifact: PreviewArtifact, method?: "GET" | "HEAD") {
  const { url, outputKind, mediaType, filename, sizeBytes, initialContent } = artifact;
  const [result, setResult] = useState<PreviewLoad | null>(null);

  useEffect(() => {
    if (initialContent !== undefined || method === undefined) return;
    const controller = new AbortController();

    async function load() {
      try {
        const response = await fetch(url, { method, signal: controller.signal });
        if (controller.signal.aborted) return;
        if (!response.ok) throw new Error(`Failed to load artifact (${response.status}).`);
        const length = response.headers?.get("Content-Length");
        const responseMedia = response.headers?.get("X-Artifact-Media-Type") || response.headers?.get("Content-Type");
        const guard = canPreviewArtifact({
          kind: outputKind,
          mediaType: responseMedia || mediaType,
          filename,
          sizeBytes: length ? Number(length) : sizeBytes,
        });
        if (!guard.previewable) {
          setResult({ reason: guard.reason ?? "Preview is unavailable for this artifact." });
          controller.abort();
          return;
        }
        const content = method === "HEAD" ? "" : await response.text();
        if (!controller.signal.aborted) setResult({ content, mediaType: responseMedia ?? undefined });
      } catch (error) {
        if (!controller.signal.aborted) {
          setResult({ error: error instanceof Error ? error.message : String(error) });
        }
      }
    }

    void load();
    return () => controller.abort();
  }, [url, outputKind, mediaType, filename, sizeBytes, initialContent, method]);

  return initialContent !== undefined ? { content: initialContent } : result;
}

export function PreviewLoading() {
  return <div role="status" className="p-10 text-center text-sm text-[var(--text-secondary)]">Loading preview...</div>;
}

export function PreviewError({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded border border-[var(--color-error)] bg-[var(--bg-error-subtle)] p-3 text-xs text-[var(--color-status-failed)]">
      {message}
    </div>
  );
}

export function ArtifactFilePreview({ artifact, viewerPage = false }: {
  artifact: PreviewArtifact;
  viewerPage?: boolean;
}) {
  const { url, title, filename, mediaType, sizeBytes, outputKind, entryPath } = artifact;
  const [source, setSource] = useState(false);
  const initialKind = detectPreviewKind(mediaType, filename);
  const guard = canPreviewArtifact({ kind: outputKind, mediaType, filename, sizeBytes });
  const directMedia = initialKind === "pdf" || initialKind === "image" || initialKind === "audio";
  const mediaNeedsCheck = entryPath !== undefined && !viewerPage;
  const method = directMedia ? (mediaNeedsCheck ? "HEAD" : undefined) : "GET";
  const result = useArtifactContent(artifact, guard.previewable ? method : undefined);
  const reason = guard.reason ?? (result && "reason" in result ? result.reason : undefined);
  const loaded = result && "content" in result ? result : null;
  const raw = loaded?.content ?? "";
  const kind = detectPreviewKind(loaded?.mediaType ?? mediaType, filename);
  const isHtml = kind === "html" && loaded !== null && !reason;
  const viewHref = `${artifact.outputUrl ?? url}/view${entryPath ? `?entry=${encodeURIComponent(entryPath)}` : ""}`;
  const showViewerLink = !viewerPage && outputKind === "file" && !reason;
  const display = outputKind === "scalar" ? unwrapScalarOutput(raw) : { text: raw, isScalarPrimitive: false };
  const effectiveKind = kind === "json" && display.isScalarPrimitive ? "text" : kind;

  return (
    <>
      <div className="preview-note-banner shrink-0 flex-wrap">
        <div className="preview-note-text">{entryPath ?? filename ?? title}{mediaType && ` (${mediaType})`}</div>
        <div className="flex flex-wrap gap-2">
          {isHtml && (
            <button type="button" className="preview-download-button" onClick={() => setSource(value => !value)}>
              {source ? "View report" : "View source"}
            </button>
          )}
          <a href={downloadUrl(url)} download={filename || title} className="preview-download-button">
            <FeatherIcon name="download" size={13} /> Download
          </a>
          {showViewerLink && (
            <a href={viewHref} target="_blank" rel="noopener" className="preview-download-button">
              <FeatherIcon name="external-link" size={13} /> Open in new tab
            </a>
          )}
        </div>
      </div>
      <div className={isHtml && !source ? "preview-content-box preview-content-frame" : "preview-content-box"}>
        {reason ? (
          <div data-testid="preview-unavailable-notice" className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] p-4 text-center text-xs">
            {reason}
          </div>
        ) : result && "error" in result ? (
          <PreviewError message={result.error} />
        ) : result === null && method ? (
          <PreviewLoading />
        ) : (
          <>
            {kind === "pdf" && <PdfPreviewer url={url} title={title} />}
            {kind === "image" && <ImagePreviewer url={url} alt={title} />}
            {kind === "audio" && (
              <div data-testid="audio-previewer" className="my-2 flex flex-col items-center rounded border border-[var(--border-subtle)] bg-[var(--bg-app)] p-8">
                <FeatherIcon name="music" size={36} className="mb-4 text-[var(--color-primary)]" />
                <audio data-testid="audio-element" controls src={url} className="w-full max-w-md" />
              </div>
            )}
            {(kind === "csv" || kind === "tsv") && <CsvPreviewer content={raw} delimiter={kind === "csv" ? "," : "\t"} />}
            {effectiveKind === "json" && <JsonPreviewer content={display.text} />}
            {effectiveKind === "markdown" && <MarkdownPreviewer content={display.text} />}
            {effectiveKind === "text" && <TextPreviewer content={display.text} />}
            {isHtml && (source ? <pre className="whitespace-pre-wrap break-words text-xs">{raw}</pre> : <HtmlPreviewer content={raw} />)}
          </>
        )}
      </div>
    </>
  );
}
