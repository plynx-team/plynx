import { useCallback, useId, useLayoutEffect, useRef } from "react";
import { FeatherIcon } from "../components/FeatherIcon";
import { PREVIEW_MODAL_BOUNDS_STORAGE_KEY, useModalDismiss, useResizableModal } from "../utils/resizable";
import { ArtifactFilePreview, type PreviewArtifact } from "./ArtifactFilePreview";
import { DirectoryArtifact } from "./DirectoryArtifact";

export { DirectoryPreviewer, MAX_DIRECTORY_PREVIEW_ROWS, MAX_DIRECTORY_ZIP_BYTES } from "./DirectoryPreviewer";
export { MAX_TEXT_PREVIEW_BYTES, MAX_MEDIA_PREVIEW_BYTES, MAX_HTML_PREVIEW_BYTES, canPreviewArtifact, detectPreviewKind, unwrapScalarOutput } from "./artifactTypes";

export interface ArtifactPreviewDialogProps extends PreviewArtifact {
  onClose: () => void;
}

export function ArtifactPreviewDialog({
  onClose,
  ...artifact
}: ArtifactPreviewDialogProps) {
  const { title } = artifact;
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
  useLayoutEffect(() => {
    closedRef.current = false;
    const dialog = dialogRef.current!;
    dialog.showModal();
    closeButtonRef.current?.focus();
    return () => dialog.close();
  }, []);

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

        {artifact.outputKind === "directory" ? (
          <DirectoryArtifact key={artifact.url} artifact={artifact} />
        ) : (
          <ArtifactFilePreview key={[artifact.url, artifact.outputKind, artifact.mediaType, artifact.filename, artifact.sizeBytes].join('|')} artifact={artifact} />
        )}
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
