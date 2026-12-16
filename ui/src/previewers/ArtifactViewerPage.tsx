import { useEffect, useState } from "react";
import { ArtifactFilePreview, entryUrl, PreviewError, PreviewLoading, type PreviewArtifact } from "./ArtifactFilePreview";

function responseFilename(response: Response): string | undefined {
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const encoded = disposition.match(/filename\*=utf-8''([^;]+)/i);
  return encoded ? decodeURIComponent(encoded[1]) : disposition.match(/filename="([^"]+)"/i)?.[1];
}

export function ArtifactViewerPage({ outputUrl, entryPath }: {
  outputUrl: string;
  entryPath: string | null;
}) {
  const [artifact, setArtifact] = useState<PreviewArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        if (entryPath !== null && (
          entryPath.includes("\\") || entryPath.includes("\0") || /^[a-z]:/i.test(entryPath) ||
          entryPath.split("/").some(segment => segment === "" || segment === "." || segment === "..")
        )) {
          throw new Error("Invalid directory entry path.");
        }
        const url = entryPath !== null ? entryUrl(outputUrl, entryPath) : outputUrl;
        const response = await fetch(url, { method: "HEAD", signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`Failed to load artifact (${response.status}).`);
        const filename = responseFilename(response);
        if (!filename) throw new Error("Select a file output or a directory entry.");
        const size = response.headers.get("Content-Length");
        const title = entryPath ?? filename;
        if (!controller.signal.aborted) {
          document.title = `${title} · PLynx`;
          setArtifact({
            url,
            title,
            outputKind: "file",
            filename,
            entryPath: entryPath ?? undefined,
            mediaType: response.headers.get("X-Artifact-Media-Type"),
            sizeBytes: size === null ? undefined : Number(size),
          });
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      }
    }
    void load();
    return () => controller.abort();
  }, [outputUrl, entryPath]);

  return (
    <main aria-label="Artifact viewer" className="flex h-dvh min-h-0 flex-col">
      <h1 className="border-b border-[var(--border-subtle)] bg-[var(--bg-header)] px-4 py-2 text-sm font-semibold">Artifact preview</h1>
      {error ? <PreviewError message={error} /> : artifact
        ? <ArtifactFilePreview artifact={artifact} viewerPage />
        : <PreviewLoading />}
    </main>
  );
}
