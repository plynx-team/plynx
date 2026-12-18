"""File formats and content policy for artifact previews."""

import re

# Keep filename inference deterministic across Python versions and operating systems.
# The TypeScript generator shares these rules with the gallery and file viewer.
_FORMATS: tuple[tuple[str, str, str], ...] = (
    ("html", "text/html", "html htm"),
    ("image", "image/svg+xml", "svg"),
    ("image", "image/avif", "avif"),
    ("image", "image/bmp", "bmp"),
    ("image", "image/gif", "gif"),
    ("image", "image/vnd.microsoft.icon", "ico"),
    ("image", "image/jpeg", "jpg jpeg"),
    ("image", "image/png", "png"),
    ("image", "image/tiff", "tif tiff"),
    ("image", "image/webp", "webp"),
    ("audio", "audio/aac", "aac"),
    ("audio", "audio/x-aiff", "aif aiff"),
    ("audio", "audio/flac", "flac"),
    ("audio", "audio/mp4", "m4a"),
    ("audio", "audio/mpeg", "mp3"),
    ("audio", "audio/ogg", "oga ogg"),
    ("audio", "audio/opus", "opus"),
    ("audio", "audio/wav", "wav"),
    ("video", "video/mp4", "mp4 m4v"),
    ("video", "video/quicktime", "mov"),
    ("video", "video/webm", "webm"),
    ("video", "video/ogg", "ogv"),
    ("video", "video/x-msvideo", "avi"),
    ("video", "video/x-matroska", "mkv"),
    ("pdf", "application/pdf", "pdf"),
    ("csv", "text/csv", "csv"),
    ("tsv", "text/tab-separated-values", "tsv"),
    ("json", "application/json", "json"),
    ("markdown", "text/markdown", "md markdown"),
    ("text", "text/plain", "txt log ini cfg conf srt c h"),
    ("text", "text/css", "css"),
    ("text", "text/x-python", "py"),
    ("text", "text/javascript", "js jsx"),
    ("text", "text/typescript", "ts tsx"),
    ("text", "text/x-shellscript", "sh bash zsh"),
    ("text", "text/vtt", "vtt"),
    ("text", "text/richtext", "rtx"),
    ("text", "text/x-sgml", "sgml sgm"),
    ("text", "text/vcard", "vcf"),
    ("text", "application/javascript", ""),
    ("text", "application/xml", "xml xsl"),
    ("text", "application/yaml", "yaml yml"),
    ("text", "application/x-yaml", ""),
    ("text", "application/toml", "toml"),
    ("text", "application/sql", "sql"),
    ("binary", "audio/midi", "mid midi"),
    ("binary", "audio/x-midi", ""),
    ("binary", "application/zip", "zip"),
    ("binary", "application/gzip", "gz tgz"),
    ("binary", "application/x-tar", "tar"),
    ("binary", "application/msword", "doc"),
    ("binary", "application/wasm", "wasm"),
    (
        "binary",
        "application/octet-stream",
        "pptx ppt docx xlsx xls bz2 xz 7z rar parquet feather arrow npy npz pt pth onnx "
        "safetensors pkl pickle db sqlite sqlite3 bin exe dll so dylib woff woff2 ttf otf",
    ),
)
ARTIFACT_MEDIA_TYPES = {
    f".{suffix}": media for _, media, extensions in _FORMATS for suffix in extensions.split()
}
ARTIFACT_PREVIEW_KINDS = {media: kind for kind, media, _ in _FORMATS}
ARTIFACT_MEDIA_PREFIXES = {"image/": "image", "audio/": "audio", "video/": "video", "text/": "text"}
BROWSER_MEDIA_KINDS = ("image", "audio", "video", "pdf")
ACTIVE_ARTIFACT_MEDIA_TYPES = ("text/html", "image/svg+xml")
_MEDIA_TYPE_RE = re.compile(r"[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+")

REPORT_CONTENT_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline' 'wasm-unsafe-eval'; "
    "style-src 'unsafe-inline'; img-src data:; form-action 'none'; "
    "base-uri 'none'; connect-src blob:; worker-src blob:"
)


def artifact_media_type(filename: str, media_type: str | None) -> str:
    """Resolve the declared MIME type and the supported filename formats."""
    _, dot, extension = filename.rstrip().lower().rpartition(".")
    inferred = ARTIFACT_MEDIA_TYPES.get(dot + extension)
    media = (media_type or "").split(";", 1)[0].strip().lower()
    for active_format in ACTIVE_ARTIFACT_MEDIA_TYPES:
        if active_format in (media, inferred):
            return active_format
    if media in {"text/plain", "application/octet-stream"} or not _MEDIA_TYPE_RE.fullmatch(media):
        return inferred or ("text/plain" if media == "text/plain" else "application/octet-stream")
    return media


def artifact_preview_kind(media: str) -> str:
    """Return the rendering category for a resolved MIME type."""
    if media in ARTIFACT_PREVIEW_KINDS:
        return ARTIFACT_PREVIEW_KINDS[media]
    prefix = media.split("/", 1)[0] + "/"
    return ARTIFACT_MEDIA_PREFIXES.get(prefix, "binary")
