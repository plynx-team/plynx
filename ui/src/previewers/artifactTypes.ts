import {
  ACTIVE_ARTIFACT_MEDIA_TYPES,
  ARTIFACT_MEDIA_PREFIXES,
  ARTIFACT_MEDIA_TYPES,
  ARTIFACT_PREVIEW_KINDS,
  BROWSER_MEDIA_KINDS,
} from "../api/types.gen";

export const MAX_TEXT_PREVIEW_BYTES = 2 * 1024 * 1024;
export const MAX_MEDIA_PREVIEW_BYTES = 50 * 1024 * 1024;
export const MAX_HTML_PREVIEW_BYTES = 2 * 1024 * 1024;

export type PreviewKind =
  | typeof ARTIFACT_PREVIEW_KINDS[keyof typeof ARTIFACT_PREVIEW_KINDS]
  | typeof ARTIFACT_MEDIA_PREFIXES[keyof typeof ARTIFACT_MEDIA_PREFIXES];

const mediaTypes: Readonly<Partial<Record<string, string>>> = ARTIFACT_MEDIA_TYPES;
const mediaKinds: Readonly<Partial<Record<string, PreviewKind>>> = ARTIFACT_PREVIEW_KINDS;
const prefixKinds: Readonly<Partial<Record<string, PreviewKind>>> = ARTIFACT_MEDIA_PREFIXES;
const mediaTypePattern = /^[a-z0-9!#$&^_.+-]+\/[a-z0-9!#$&^_.+-]+$/;

export function detectPreviewKind(
  mediaType?: string | null,
  filename?: string,
): PreviewKind {
  let media = (mediaType || "").split(";", 1)[0].trim().toLowerCase();
  const name = (filename || "").trimEnd().toLowerCase();
  const dot = name.lastIndexOf(".");
  const inferred = dot === -1 ? undefined : mediaTypes[name.slice(dot)];
  const active = ACTIVE_ARTIFACT_MEDIA_TYPES.find(type => type === media || type === inferred);
  if (active) return mediaKinds[active] ?? "binary";
  if (media === "text/plain" || media === "application/octet-stream" || !mediaTypePattern.test(media)) {
    media = inferred ?? (media === "text/plain" || (!media && !name) ? "text/plain" : "application/octet-stream");
  }
  const prefix = media.split("/", 1)[0] + "/";
  return mediaKinds[media] ?? prefixKinds[prefix] ?? "binary";
}

export function isBrowserMedia(kind: PreviewKind): boolean {
  return BROWSER_MEDIA_KINDS.some(type => type === kind);
}

function isViewerMedia(kind: PreviewKind): boolean {
  return kind === "html" || isBrowserMedia(kind);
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
      : isBrowserMedia(previewKind) ? MAX_MEDIA_PREVIEW_BYTES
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
