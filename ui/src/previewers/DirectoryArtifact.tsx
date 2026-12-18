import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { FeatherIcon } from "../components/FeatherIcon";
import { ArtifactFilePreview, downloadUrl, entryUrl, PreviewError, PreviewLoading, useArtifactContent, type PreviewArtifact } from "./ArtifactFilePreview";
import { DirectoryPreviewer, MAX_DIRECTORY_ZIP_BYTES, parseDirectoryManifest, type DirectoryManifestEntry } from "./DirectoryPreviewer";

export function DirectoryArtifact({ artifact }: { artifact: PreviewArtifact }) {
  const result = useArtifactContent(artifact, "GET");
  const raw = result && "content" in result ? result.content : null;
  const manifest = useMemo(() => raw === null ? null : parseDirectoryManifest(raw), [raw]);
  const totalBytes = useMemo(
    () => manifest?.entries.reduce((sum, entry) => sum + entry.size_bytes, 0) ?? artifact.sizeBytes,
    [artifact.sizeBytes, manifest],
  );
  const [selection, setSelection] = useState<{ gallery: DirectoryManifestEntry[]; index: number } | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const galleryControls = useRef<HTMLDivElement>(null);
  const backButton = useRef<HTMLButtonElement>(null);
  const listingPosition = useRef<{ trigger: HTMLButtonElement; scrollTop: number } | null>(null);
  const selected = selection?.gallery[selection.index];
  const inGallery = selection !== null;
  const zipFilename = artifact.filename ?? `${artifact.title.split(".").at(-1)}.zip`;

  useLayoutEffect(() => {
    if (inGallery) {
      backButton.current?.focus();
    } else if (listingPosition.current && scroller.current) {
      const { trigger, scrollTop } = listingPosition.current;
      trigger.focus({ preventScroll: true });
      scroller.current.scrollTop = scrollTop;
      listingPosition.current = null;
    }
  }, [inGallery]);

  function move(delta: number) {
    setSelection(current => {
      if (!current) return current;
      const index = current.index + delta;
      return index >= 0 && index < current.gallery.length ? { ...current, index } : current;
    });
  }

  useEffect(() => {
    if (!inGallery) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      if (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable], [role='textbox'], audio, video, iframe")) return;
      const dialog = galleryControls.current?.closest("dialog");
      if (!dialog?.open) return;
      event.preventDefault();
      move(event.key === "ArrowLeft" ? -1 : 1);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [inGallery]);

  return (
    <>
      <div hidden={inGallery}>
        <div className="preview-note-banner">
          <div className="preview-note-text">{zipFilename}</div>
          {(totalBytes ?? 0) > MAX_DIRECTORY_ZIP_BYTES ? (
            <button type="button" disabled title="Directory exceeds 200 MiB .zip download limit"
              className="preview-download-button opacity-50" data-testid="preview-download-disabled">
              <FeatherIcon name="download" size={13} /> Download .zip
            </button>
          ) : (
            <a href={downloadUrl(artifact.url)} download={zipFilename} className="preview-download-button">
              <FeatherIcon name="download" size={13} /> Download .zip
            </a>
          )}
        </div>
      </div>
      <div hidden={inGallery} ref={scroller} className="preview-content-box">
        {manifest ? (
          <DirectoryPreviewer manifest={manifest} outputUrl={artifact.url} onOpen={(path, gallery, trigger) => {
            listingPosition.current = { trigger, scrollTop: scroller.current?.scrollTop ?? 0 };
            setSelection({ gallery, index: gallery.findIndex(entry => entry.path === path) });
          }} />
        ) : result === null ? <PreviewLoading /> : (
          <PreviewError message={"error" in result ? result.error : "Invalid directory manifest."} />
        )}
      </div>
      {selection && selected && (
        <>
          <div ref={galleryControls} className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2">
            <button ref={backButton} type="button" className="preview-download-button" onClick={() => setSelection(null)}>
              <FeatherIcon name="arrow-left" size={13} /> Back to folder
            </button>
            <div role="group" aria-label="Gallery navigation" className="flex items-center gap-2 text-xs">
              <button type="button" className="preview-download-button disabled:opacity-50"
                disabled={selection.index === 0} onClick={() => move(-1)}>Previous</button>
              <span aria-live="polite">{selection.index + 1} of {selection.gallery.length}</span>
              <button type="button" className="preview-download-button disabled:opacity-50"
                disabled={selection.index + 1 === selection.gallery.length} onClick={() => move(1)}>Next</button>
            </div>
          </div>
          <ArtifactFilePreview key={selected.path} artifact={{
            title: selected.path,
            entryPath: selected.path,
            outputUrl: artifact.url,
            filename: selected.path.split("/").at(-1),
            url: entryUrl(artifact.url, selected.path),
            sizeBytes: selected.size_bytes,
            outputKind: "file",
          }} />
        </>
      )}
    </>
  );
}
