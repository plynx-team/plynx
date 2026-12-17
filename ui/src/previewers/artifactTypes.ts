export const MAX_TEXT_PREVIEW_BYTES = 2 * 1024 * 1024;
export const MAX_MEDIA_PREVIEW_BYTES = 50 * 1024 * 1024;
export const MAX_HTML_PREVIEW_BYTES = 2 * 1024 * 1024;

const BINARY_MEDIA_TYPES = new Set([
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
  ".woff",
  ".woff2",
  ".ttf",
  ".otf",
];

const TEXT_MEDIA_TYPES = new Set([
  "application/javascript",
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
  | "html"
  | "pdf"
  | "image"
  | "audio"
  | "video"
  | "csv"
  | "tsv"
  | "json"
  | "markdown"
  | "text"
  | "binary";

export function detectPreviewKind(
  mediaType?: string | null,
  filename?: string,
): PreviewKind {
  const mt = (mediaType || "").split(";", 1)[0].trim().toLowerCase();
  const fn = (filename || "").trim().toLowerCase();

  if (mt === "text/html" || /\.html?$/.test(fn)) return "html";
  if (mt === "application/pdf" || fn.endsWith(".pdf")) return "pdf";
  if (
    mt.startsWith("image/") ||
    /\.(avif|bmp|gif|ico|jpe?g|png|svg|tiff?|webp)$/.test(fn)
  ) {
    return "image";
  }
  if (
    mt !== "audio/midi" &&
    mt !== "audio/x-midi" &&
    (mt.startsWith("audio/") ||
      /\.(aac|aiff?|flac|m4a|mp3|oga|ogg|opus|wav)$/.test(fn))
  ) {
    return "audio";
  }
  if (mt.startsWith("video/") || /\.(mp4|m4v|mov|webm|ogv|avi|mkv)$/.test(fn)) return "video";
  if (mt === "text/csv" || fn.endsWith(".csv")) return "csv";
  if (mt === "text/tab-separated-values" || fn.endsWith(".tsv")) return "tsv";
  if (mt === "application/json" || fn.endsWith(".json")) return "json";
  if (mt === "text/markdown" || /\.(md|markdown)$/.test(fn)) return "markdown";

  if (
    BINARY_MEDIA_TYPES.has(mt) ||
    mt.startsWith("application/vnd.") ||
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

function isViewerMedia(kind: PreviewKind): boolean {
  return kind === "html" || kind === "image" || kind === "audio" || kind === "video" || kind === "pdf";
}

export function canOpenArtifactInViewer(mediaType?: string | null, filename?: string): boolean {
  return isViewerMedia(detectPreviewKind(mediaType, filename));
}

export function canPreviewArtifact(opts: {
  outputType?: string;
  kind?: string;
  mediaType?: string | null;
  filename?: string;
  sizeBytes?: number | null;
  viewerPage?: boolean;
}): { previewable: boolean; reason?: string } {
  if (opts.outputType === "directory" || opts.kind === "directory") {
    return { previewable: true };
  }
  const previewKind = detectPreviewKind(opts.mediaType, opts.filename);
  if (opts.viewerPage && isViewerMedia(previewKind)) {
    return { previewable: true };
  }
  if (previewKind === "video") {
    return { previewable: false, reason: "Video plays in the artifact viewer." };
  }
  if (previewKind === "binary") {
    return {
      previewable: false,
      reason: "Binary file cannot be previewed.",
    };
  }
  if (typeof opts.sizeBytes === "number") {
    const limit = previewKind === "html" ? MAX_HTML_PREVIEW_BYTES
      : previewKind === "pdf" || previewKind === "image" || previewKind === "audio" ? MAX_MEDIA_PREVIEW_BYTES
      : MAX_TEXT_PREVIEW_BYTES;
    if (opts.sizeBytes > limit) {
      return { previewable: false, reason: `File exceeds ${limit / 1024 / 1024} MiB ${previewKind === "html" ? "HTML " : ""}preview limit.` };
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
