import { useEffect, useState } from "react";
import type { ValueTypeSpec, WidgetSpec } from "../api/types.gen";
import { FeatherIcon } from "../components/FeatherIcon";
import { TypedValueHost } from "../widgets";
import { ArtifactViewerLink } from "./ArtifactViewerLink";
import { CsvPreviewer } from "./CsvPreviewer";
import { HtmlPreviewer } from "./HtmlPreviewer";
import { ImagePreviewer } from "./ImagePreviewer";
import { JsonPreviewer } from "./JsonPreviewer";
import { MarkdownPreviewer } from "./MarkdownPreviewer";
import { PdfPreviewer } from "./PdfPreviewer";
import { TextPreviewer } from "./TextPreviewer";
import { canOpenArtifactInViewer, canPreviewArtifact, detectPreviewKind, isBrowserMedia, unwrapScalarOutput } from "./artifactTypes";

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
  valueType?: ValueTypeSpec | null;
  widget?: WidgetSpec | null;
  scalarValue?: unknown;
  hasScalarValue?: boolean;
}

export function entryUrl(outputUrl: string, path: string): string {
  return `${outputUrl}/entries/${path.split("/").map(encodeURIComponent).join("/")}`;
}

export function downloadUrl(url: string): string {
  return `${url}${url.includes("?") ? "&" : "?"}download=1`;
}

type PreviewLoad = { content: string; mediaType?: string } | { error: string } | { reason: string; mediaType?: string };

export function useArtifactContent(artifact: PreviewArtifact, method?: "GET" | "HEAD", viewerPage = false) {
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
          viewerPage,
        });
        if (!guard.previewable) {
          setResult({
            reason: guard.reason ?? "Preview is unavailable for this artifact.",
            mediaType: responseMedia ?? undefined,
          });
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
  }, [url, outputKind, mediaType, filename, sizeBytes, initialContent, method, viewerPage]);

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
  const [videoError, setVideoError] = useState(false);
  const initialKind = detectPreviewKind(mediaType, filename);
  const guard = canPreviewArtifact({ kind: outputKind, mediaType, filename, sizeBytes, viewerPage });
  const directMedia = isBrowserMedia(initialKind);
  const mediaNeedsCheck = entryPath !== undefined && !viewerPage;
  const method = directMedia ? (mediaNeedsCheck ? "HEAD" : undefined) : "GET";
  const result = useArtifactContent(artifact, guard.previewable ? method : undefined, viewerPage);
  const reason = guard.reason ?? (result && "reason" in result ? result.reason : undefined);
  const loaded = result && "content" in result ? result : null;
  const raw = loaded?.content ?? "";
  const resolvedMedia = result && "mediaType" in result ? result.mediaType ?? mediaType : mediaType;
  const openRaw = canOpenArtifactInViewer(resolvedMedia, filename);
  const kind = detectPreviewKind(resolvedMedia, filename);
  const isHtml = kind === "html" && loaded !== null && !reason;
  const showViewerLink = !viewerPage && outputKind === "file" &&
    (!reason || openRaw);
  const display = outputKind === "scalar" ? unwrapScalarOutput(raw) : { text: raw, isScalarPrimitive: false };
  const effectiveKind = kind === "json" && display.isScalarPrimitive ? "text" : kind;
  let parsedScalar: { present: boolean; value: unknown } = {
    present: Boolean(artifact.hasScalarValue),
    value: artifact.scalarValue,
  };
  if (!parsedScalar.present && outputKind === "scalar" && raw) {
    try {
      const envelope = JSON.parse(raw) as unknown;
      if (
        envelope &&
        typeof envelope === "object" &&
        "kind" in envelope &&
        (envelope as Record<string, unknown>).kind === "scalar" &&
        "value" in envelope
      ) {
        parsedScalar = {
          present: true,
          value: (envelope as Record<string, unknown>).value,
        };
      }
    } catch {
      // Fall back to JSON text view if unparseable
    }
  }
  const showTypedWidget =
    outputKind === "scalar" &&
    Boolean(artifact.valueType && artifact.widget && parsedScalar.present);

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
            <ArtifactViewerLink outputUrl={artifact.outputUrl ?? url} entryPath={entryPath}
              className="preview-download-button" raw={openRaw} />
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
            {kind === "video" && (
              videoError ? <PreviewError message="This video could not be played in your browser." /> :
                <video controls preload="metadata" src={url} aria-label={title}
                  className="mx-auto max-h-[75vh] max-w-full" onError={() => setVideoError(true)} />
            )}
            {(kind === "csv" || kind === "tsv") && <CsvPreviewer content={raw} delimiter={kind === "csv" ? "," : "\t"} />}
            {showTypedWidget && artifact.valueType ? (
              <TypedValueHost
                label={title}
                bindingId={`preview-dialog:${url}`}
                valueType={artifact.valueType}
                widget={artifact.widget}
                resolvedValue={{
                  value: parsedScalar.value,
                  hasValue: true,
                  defaultValue: null,
                  hasDefault: false,
                }}
                hostEditable={false}
                preferFullInline={true}
                testId="preview-typed-widget"
              />
            ) : (
              effectiveKind === "json" && <JsonPreviewer content={display.text} />
            )}
            {effectiveKind === "markdown" && <MarkdownPreviewer content={display.text} />}
            {effectiveKind === "text" && <TextPreviewer content={display.text} />}
            {isHtml && (source ? <pre className="whitespace-pre-wrap break-words text-xs">{raw}</pre> : <HtmlPreviewer content={raw} />)}
          </>
        )}
      </div>
    </>
  );
}
