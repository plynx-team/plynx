import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { FeatherIcon } from "../components/FeatherIcon";
import {
  PREVIEW_MODAL_BOUNDS_STORAGE_KEY,
  useModalDismiss,
  useResizableModal,
} from "../utils/resizable";
import { CsvPreviewer } from "./CsvPreviewer";
import {
  DirectoryPreviewer,
  MAX_DIRECTORY_PREVIEW_ROWS,
  MAX_DIRECTORY_ZIP_BYTES,
  parseDirectoryManifest,
} from "./DirectoryPreviewer";
import { ImagePreviewer } from "./ImagePreviewer";
import { JsonPreviewer } from "./JsonPreviewer";
import { MarkdownPreviewer } from "./MarkdownPreviewer";
import { PdfPreviewer } from "./PdfPreviewer";
import { TextPreviewer } from "./TextPreviewer";

export {
  DirectoryPreviewer,
  MAX_DIRECTORY_PREVIEW_ROWS,
  MAX_DIRECTORY_ZIP_BYTES,
};

export const MAX_TEXT_PREVIEW_BYTES = 2 * 1024 * 1024;
export const MAX_MEDIA_PREVIEW_BYTES = 50 * 1024 * 1024;

const BINARY_MEDIA_TYPES = new Set([
  "application/octet-stream",
  "audio/midi",
  "audio/x-midi",
  "application/zip",
  "application/gzip",
  "application/x-tar",
  "application/msword",
]);

const BINARY_EXTENSIONS = [
  ".pptx",
  ".ppt",
  ".docx",
  ".doc",
  ".xlsx",
  ".xls",
  ".zip",
  ".tar",
  ".gz",
  ".tgz",
  ".bz2",
  ".xz",
  ".7z",
  ".rar",
  ".parquet",
  ".feather",
  ".arrow",
  ".npy",
  ".npz",
  ".pt",
  ".pth",
  ".onnx",
  ".safetensors",
  ".pkl",
  ".pickle",
  ".db",
  ".sqlite",
  ".sqlite3",
  ".bin",
  ".exe",
  ".dll",
  ".so",
  ".dylib",
  ".wasm",
  ".mid",
  ".midi",
  ".mp4",
  ".mov",
  ".avi",
  ".mkv",
  ".webm",
  ".woff",
  ".woff2",
  ".ttf",
  ".otf",
];

const TEXT_MEDIA_TYPES = new Set([
  "application/xml",
  "application/yaml",
  "application/x-yaml",
  "application/sql",
]);

const TEXT_EXTENSIONS = [
  ".txt",
  ".log",
  ".py",
  ".js",
  ".ts",
  ".tsx",
  ".jsx",
  ".css",
  ".html",
  ".htm",
  ".xml",
  ".yaml",
  ".yml",
  ".toml",
  ".ini",
  ".cfg",
  ".conf",
  ".sh",
  ".bash",
  ".zsh",
  ".sql",
];

export type PreviewKind =
  | "pdf"
  | "image"
  | "audio"
  | "csv"
  | "tsv"
  | "json"
  | "markdown"
  | "text"
  | "binary";

export interface ArtifactPreviewDialogProps {
  title: string;
  url: string;
  mediaType?: string | null;
  filename?: string;
  sizeBytes?: number;
  outputKind?: string;
  initialContent?: string;
  onClose: () => void;
}

export function detectPreviewKind(
  mediaType?: string | null,
  filename?: string,
): PreviewKind {
  const mt = (mediaType || "").split(";", 1)[0].trim().toLowerCase();
  const fn = (filename || "").trim().toLowerCase();

  if (mt === "application/pdf" || fn.endsWith(".pdf")) return "pdf";
  if (
    mt.startsWith("image/") ||
    fn.endsWith(".png") ||
    fn.endsWith(".jpg") ||
    fn.endsWith(".jpeg") ||
    fn.endsWith(".gif") ||
    fn.endsWith(".svg") ||
    fn.endsWith(".webp")
  ) {
    return "image";
  }
  if (
    mt !== "audio/midi" &&
    mt !== "audio/x-midi" &&
    (mt.startsWith("audio/") ||
      fn.endsWith(".wav") ||
      fn.endsWith(".mp3") ||
      fn.endsWith(".ogg") ||
      fn.endsWith(".m4a"))
  ) {
    return "audio";
  }
  if (mt === "text/csv" || fn.endsWith(".csv")) return "csv";
  if (mt === "text/tab-separated-values" || fn.endsWith(".tsv")) return "tsv";
  if (mt === "application/json" || fn.endsWith(".json")) return "json";
  if (mt === "text/markdown" || fn.endsWith(".md")) return "markdown";

  if (
    BINARY_MEDIA_TYPES.has(mt) ||
    mt.startsWith("application/vnd.") ||
    mt.startsWith("video/") ||
    mt.startsWith("font/") ||
    BINARY_EXTENSIONS.some((ext) => fn.endsWith(ext))
  ) {
    return "binary";
  }

  if (
    mt.startsWith("text/") ||
    TEXT_MEDIA_TYPES.has(mt) ||
    TEXT_EXTENSIONS.some((ext) => fn.endsWith(ext)) ||
    (!mt && !fn)
  ) {
    return "text";
  }

  return "binary";
}

export function canPreviewArtifact(opts: {
  outputType?: string;
  kind?: string;
  mediaType?: string | null;
  filename?: string;
  sizeBytes?: number | null;
}): { previewable: boolean; reason?: string } {
  if (opts.outputType === "directory" || opts.kind === "directory") {
    return { previewable: true };
  }
  const previewKind = detectPreviewKind(opts.mediaType, opts.filename);
  if (previewKind === "binary") {
    return {
      previewable: false,
      reason: "Binary file cannot be previewed.",
    };
  }
  if (typeof opts.sizeBytes === "number") {
    if (
      previewKind === "pdf" ||
      previewKind === "image" ||
      previewKind === "audio"
    ) {
      if (opts.sizeBytes > MAX_MEDIA_PREVIEW_BYTES) {
        return {
          previewable: false,
          reason: "File exceeds 50 MiB preview limit.",
        };
      }
    } else if (opts.sizeBytes > MAX_TEXT_PREVIEW_BYTES) {
      return {
        previewable: false,
        reason: "File exceeds 2 MiB preview limit.",
      };
    }
  }
  return { previewable: true };
}

export interface UnwrappedOutputPreview {
  text: string;
  isScalarPrimitive: boolean;
}

/**
 * Unwrap PLynx's scalar output REST envelope (`{"kind": "scalar", "value": ...}`)
 * so primitive outputs display their raw value instead of protocol JSON.
 */
export function unwrapScalarOutput(content: string): UnwrappedOutputPreview {
  try {
    const parsed: unknown = JSON.parse(content);
    if (
      parsed !== null &&
      typeof parsed === "object" &&
      !Array.isArray(parsed)
    ) {
      const record = parsed as Record<string, unknown>;
      const keys = Object.keys(record);
      if (
        keys.length === 2 &&
        record.kind === "scalar" &&
        "value" in record
      ) {
        const val = record.value;
        if (val === null || typeof val !== "object") {
          return {
            text: typeof val === "string" ? val : String(val),
            isScalarPrimitive: true,
          };
        }
        return {
          text: JSON.stringify(val, null, 2),
          isScalarPrimitive: false,
        };
      }
    }
  } catch {
    // Not JSON; render as-is
  }
  return { text: content, isScalarPrimitive: false };
}

export function ArtifactPreviewDialog({
  title,
  url,
  mediaType,
  filename,
  sizeBytes,
  outputKind,
  initialContent,
  onClose,
}: ArtifactPreviewDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const closedRef = useRef<boolean>(false);
  const titleId = useId();

  const triggerClose = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    onClose();
  }, [onClose]);

  const { onBackdropPointerDownCapture, onBackdropClick } = useModalDismiss({
    isOpen: true,
    canDismiss: true,
    onClose: triggerClose,
  });

  const {
    maximized,
    windowRef,
    windowStyle,
    toggleMaximized,
    startResize,
    resetBounds,
  } = useResizableModal({
    storageKey: PREVIEW_MODAL_BOUNDS_STORAGE_KEY,
    fallbackWidth: 896,
    fallbackHeight: 560,
  });
  const isDirectoryHint = outputKind === "directory";
  const initialGuard = canPreviewArtifact({
    kind: outputKind,
    mediaType,
    filename,
    sizeBytes,
  });
  const kind = isDirectoryHint ? "json" : detectPreviewKind(mediaType, filename);
  const isDirectUrl = !isDirectoryHint && (kind === "pdf" || kind === "image" || kind === "audio");
  const [content, setContent] = useState<string>(initialContent || "");
  const [loading, setLoading] = useState<boolean>(
    Boolean(initialGuard.previewable && !isDirectUrl && initialContent === undefined),
  );
  const [error, setError] = useState<string | null>(null);
  const [unavailableReason, setUnavailableReason] = useState<string | null>(null);

  const effectiveUnavailableReason = !initialGuard.previewable
    ? (initialGuard.reason ?? "Preview is unavailable for this artifact.")
    : unavailableReason;
  const downloadHref = url.includes("?") ? `${url}&download=1` : `${url}?download=1`;
  const parsedDirectory =
    !isDirectUrl && content ? parseDirectoryManifest(content) : null;
  const isDirectory = isDirectoryHint || parsedDirectory !== null;
  const directoryTotalBytes = parsedDirectory
    ? parsedDirectory.entries.reduce((sum, entry) => sum + entry.size_bytes, 0)
    : isDirectoryHint && typeof sizeBytes === "number"
      ? sizeBytes
      : undefined;
  const directoryExceedsZipLimit =
    isDirectory &&
    directoryTotalBytes !== undefined &&
    directoryTotalBytes > MAX_DIRECTORY_ZIP_BYTES;
  const derivedPortName = title.includes(".")
    ? title.slice(title.lastIndexOf(".") + 1)
    : title;
  const zipFilename =
    filename && filename.toLowerCase().endsWith(".zip")
      ? filename
      : `${derivedPortName || "directory"}.zip`;
  const unwrapped =
    !isDirectory && (kind === "json" || kind === "text")
      ? unwrapScalarOutput(content)
      : { text: content, isScalarPrimitive: false };
  const effectiveKind =
    kind === "json" && unwrapped.isScalarPrimitive ? "text" : kind;
  const displayContent = unwrapped.text;

  useLayoutEffect(() => {
    closedRef.current = false;
    const dialog = dialogRef.current!;
    dialog.showModal();
    closeButtonRef.current?.focus();
    return () => dialog.close();
  }, []);

  useEffect(() => {
    const guard = canPreviewArtifact({
      kind: outputKind,
      mediaType,
      filename,
      sizeBytes,
    });
    if (!guard.previewable) {
      setUnavailableReason(guard.reason ?? "Preview is unavailable for this artifact.");
      setLoading(false);
      return;
    }
    setUnavailableReason(null);
    if (initialContent !== undefined) {
      setContent(initialContent);
      setLoading(false);
      return;
    }
    if (isDirectUrl) {
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    let active = true;
    setLoading(true);
    setError(null);

    fetch(url, { signal: controller.signal })
      .then((res) => {
        if (!res.ok)
          throw new Error(`Failed to load artifact (${res.status})`);
        const rawLength = res.headers?.get?.("Content-Length");
        const parsedLength =
          rawLength !== null && rawLength !== undefined && rawLength !== ""
            ? Number(rawLength)
            : NaN;
        if (Number.isFinite(parsedLength) && parsedLength > MAX_TEXT_PREVIEW_BYTES) {
          controller.abort();
          if (active) {
            setUnavailableReason("File exceeds 2 MiB preview limit.");
            setLoading(false);
          }
          return null;
        }
        const contentType = res.headers?.get?.("Content-Type");
        if (
          !isDirectoryHint &&
          detectPreviewKind(contentType || mediaType, filename) === "binary"
        ) {
          controller.abort();
          if (active) {
            setUnavailableReason("Binary file cannot be previewed.");
            setLoading(false);
          }
          return null;
        }
        return res.text();
      })
      .then((text) => {
        if (text === null) return;
        if (active) {
          setContent(text);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [url, isDirectUrl, isDirectoryHint, initialContent, outputKind, mediaType, filename, sizeBytes]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={event => {
        event.preventDefault();
        triggerClose();
      }}
      onPointerDownCapture={onBackdropPointerDownCapture}
      onClick={onBackdropClick}
      data-testid="artifact-preview-dialog"
      className="artifact-preview"
    >
      <div
        ref={windowRef}
        data-testid="artifact-preview-window"
        className="PreviewDialogWindow w-full max-w-4xl max-h-[90vh]"
        style={windowStyle}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Dialog Header */}
        <div
          className="flex items-center justify-between px-4 py-2.5 shrink-0"
          style={{
            backgroundColor: "var(--bg-header)",
            borderBottom: "1px solid var(--border-subtle)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <FeatherIcon
              name="eye"
              size={15}
              style={{ color: "var(--color-primary)" }}
            />
            <h2 id={titleId} className="text-sm font-semibold [overflow-wrap:anywhere]">{title}</h2>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={toggleMaximized}
              aria-label={maximized ? "Restore dialog size" : "Maximize dialog"}
              title={maximized ? "Restore dialog size" : "Maximize dialog"}
              data-testid="btn-toggle-maximize-modal"
              className="shrink-0 p-1"
              style={{ color: "var(--text-secondary)" }}
            >
              <FeatherIcon name={maximized ? "minimize-2" : "maximize-2"} size={14} />
            </button>
            <button
              ref={closeButtonRef}
              autoFocus
              type="button"
              onClick={triggerClose}
              aria-label="Close dialog"
              className="shrink-0 p-1"
              style={{ color: "var(--text-secondary)" }}
            >
              <FeatherIcon name="x" size={16} />
            </button>
          </div>
        </div>

        {/* Informational Note Banner */}
        <div className="preview-note-banner shrink-0">
          <div className="preview-note-text font-mono">
            {isDirectory ? zipFilename : filename || title}{" "}
            {mediaType && !isDirectory ? `(${mediaType})` : ""}
          </div>
          {isDirectory && directoryExceedsZipLimit ? (
            <button
              type="button"
              disabled
              title="Directory exceeds 200 MiB .zip download limit"
              className="preview-download-button opacity-50 cursor-not-allowed"
              data-testid="preview-download-disabled"
            >
              <FeatherIcon name="download" size={13} />
              <span>Download .zip</span>
            </button>
          ) : (
            <a
              href={downloadHref}
              download={isDirectory ? zipFilename : filename || title}
              className="preview-download-button"
            >
              <FeatherIcon name="download" size={13} />
              <span>{isDirectory ? "Download .zip" : "Download"}</span>
            </a>
          )}
        </div>

        {/* Dialog Content */}
        <div className="preview-content-box">
          {effectiveUnavailableReason ? (
            <div
              data-testid="preview-unavailable-notice"
              className="rounded p-4 text-center text-xs space-y-1.5"
              style={{
                backgroundColor: "var(--bg-panel-secondary)",
                border: "1px solid var(--border-subtle)",
                color: "var(--text-secondary)",
              }}
            >
              <p className="font-semibold" style={{ color: "var(--text-primary)" }}>
                {effectiveUnavailableReason}
              </p>
              <p>Click Download above to save and inspect this file locally.</p>
            </div>
          ) : error ? (
            <div
              role="alert"
              className="rounded p-3 text-xs"
              style={{
                border: "1px solid var(--color-error)",
                backgroundColor: "var(--bg-error-subtle)",
                color: "var(--color-status-failed)",
              }}
            >
              {error}
            </div>
          ) : loading ? (
            <div
              className="p-10 text-center text-sm"
              style={{ color: "var(--text-secondary)" }}
            >
              Loading preview...
            </div>
          ) : (
            <div>
              {parsedDirectory ? (
                <DirectoryPreviewer manifest={parsedDirectory} />
              ) : (
                <>
                  {kind === "pdf" && <PdfPreviewer url={url} title={title} />}
                  {kind === "image" && <ImagePreviewer url={url} alt={title} />}
                  {kind === "audio" && (
                    <div
                      data-testid="audio-previewer"
                      className="flex flex-col items-center justify-center p-8 bg-[var(--bg-app)] rounded border border-[var(--border-subtle)] my-2"
                    >
                      <FeatherIcon
                        name="music"
                        size={36}
                        className="text-[var(--color-primary)] mb-4"
                      />
                      <audio
                        data-testid="audio-element"
                        controls
                        src={url}
                        className="w-full max-w-md"
                      />
                    </div>
                  )}
                  {kind === "csv" && (
                    <CsvPreviewer content={content} delimiter="," />
                  )}
                  {kind === "tsv" && (
                    <CsvPreviewer content={content} delimiter="\t" />
                  )}
                  {effectiveKind === "json" && <JsonPreviewer content={displayContent} />}
                  {effectiveKind === "markdown" && <MarkdownPreviewer content={displayContent} />}
                  {effectiveKind === "text" && <TextPreviewer content={displayContent} />}
                </>
              )}
            </div>
          )}
        </div>
        {!maximized && (
          <>
            <div
              data-testid="modal-resize-handle-e"
              className="modal-resize-handle-e"
              onPointerDown={(e) => startResize("e", e)}
              onDoubleClick={resetBounds}
            />
            <div
              data-testid="modal-resize-handle-s"
              className="modal-resize-handle-s"
              onPointerDown={(e) => startResize("s", e)}
              onDoubleClick={resetBounds}
            />
            <div
              data-testid="modal-resize-handle-se"
              className="modal-resize-handle-se"
              onPointerDown={(e) => startResize("se", e)}
              onDoubleClick={resetBounds}
            />
          </>
        )}
      </div>
    </dialog>
  );
}
