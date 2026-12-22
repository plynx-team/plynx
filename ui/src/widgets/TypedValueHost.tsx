import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { WidgetSpec } from "../api/types.gen";
import { FeatherIcon } from "../components/FeatherIcon";
import {
  WIDGET_MODAL_BOUNDS_STORAGE_KEY,
  useModalDismiss,
  useResizableModal,
} from "../utils/resizable";
import { TypedSchemaEditor } from "./TypedSchemaEditor";
import { WidgetFrame } from "./WidgetFrame";
import {
  isCompatibleWidget,
  summarizeTypedValue,
  type ResolvedTypedValue,
  type WidgetArtifactGrantSource,
  type WidgetArtifactHandle,
} from "./protocol";

interface WidgetFullDialogProps {
  title: string;
  widget: WidgetSpec;
  valueId: string;
  version: number;
  bindingId: string;
  resolvedValue: ResolvedTypedValue;
  context?: Record<string, unknown>;
  artifacts?: Record<string, WidgetArtifactHandle>;
  artifactGrantSource?: WidgetArtifactGrantSource | null;
  hostEditable: boolean;
  onDraftChange?: (nextValue: unknown) => void;
  onRendererFailure: (reason: string) => void;
  onClose: () => void;
}

function serializeDraft(value: unknown): string | undefined {
  return JSON.stringify(value, (_key, entry: unknown) => {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) return entry;
    const record = entry as Record<string, unknown>;
    return Object.fromEntries(Object.keys(record).sort().map((key) => [key, record[key]]));
  });
}

function WidgetFullDialog({
  title,
  widget,
  valueId,
  version,
  bindingId,
  resolvedValue,
  context,
  artifacts,
  artifactGrantSource,
  hostEditable,
  onDraftChange,
  onRendererFailure,
  onClose,
}: WidgetFullDialogProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const discardDialogRef = useRef<HTMLDialogElement>(null);
  const closedRef = useRef(false);
  const [draft, setDraft] = useState<{ value: unknown } | null>(null);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const fullSpec = widget.views.full!;
  const confirmEdits = Boolean(fullSpec.confirm_edits && fullSpec.editable && hostEditable);
  const stagedValue = confirmEdits && draft
    ? { ...resolvedValue, value: draft.value, hasValue: true }
    : resolvedValue;
  const hasChanges = confirmEdits && draft !== null && (
    (!resolvedValue.hasValue && !resolvedValue.hasDefault) ||
    serializeDraft(draft.value) !== serializeDraft(resolvedValue.value)
  );

  const close = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    onClose();
  }, [onClose]);

  const requestClose = useCallback(() => {
    if (confirmDiscard) setConfirmDiscard(false);
    else if (hasChanges) setConfirmDiscard(true);
    else close();
  }, [close, confirmDiscard, hasChanges]);

  const { onBackdropPointerDownCapture, onBackdropClick } = useModalDismiss({
    isOpen: true,
    canDismiss: true,
    onClose: requestClose,
    listenEscape: false,
  });

  useEffect(() => {
    const handleCaptureEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation?.();
      requestClose();
    };
    window.addEventListener("keydown", handleCaptureEscape, true);
    return () => window.removeEventListener("keydown", handleCaptureEscape, true);
  }, [requestClose]);

  const {
    maximized,
    windowRef,
    windowStyle,
    toggleMaximized,
    startResize,
    resetBounds,
  } = useResizableModal({
    storageKey: WIDGET_MODAL_BOUNDS_STORAGE_KEY,
    fallbackWidth: 780,
    fallbackHeight: 560,
  });

  useLayoutEffect(() => {
    closedRef.current = false;
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function" && !dialog.open) {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    closeButtonRef.current?.focus();
    return () => {
      if (typeof dialog.close === "function" && dialog.open) {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    };
  }, []);

  useLayoutEffect(() => {
    if (!confirmDiscard) return;
    const dialog = discardDialogRef.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    return () => {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    };
  }, [confirmDiscard]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        requestClose();
      }}
      onPointerDownCapture={onBackdropPointerDownCapture}
      onClick={onBackdropClick}
      data-testid="widget-full-dialog"
      className="artifact-preview"
    >
      <div
        ref={windowRef}
        data-testid="widget-full-dialog-window"
        className="PreviewDialogWindow w-full max-w-3xl max-h-[min(90dvh,calc(100dvh-2rem))]"
        style={windowStyle}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex items-center justify-between px-4 py-2.5 shrink-0"
          style={{
            backgroundColor: "var(--bg-header)",
            borderBottom: "1px solid var(--border-subtle)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <FeatherIcon
              name="sliders"
              size={15}
              style={{ color: "var(--color-primary)" }}
            />
            <h2
              id={titleId}
              className="text-sm font-semibold [overflow-wrap:anywhere]"
            >
              {title}
            </h2>
            {(!hostEditable || !fullSpec.editable) && (
              <span className="status-badge !text-[10px]">Read-only</span>
            )}
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={toggleMaximized}
              aria-label={maximized ? "Restore dialog size" : "Maximize dialog"}
              title={maximized ? "Restore dialog size" : "Maximize dialog"}
              className="shrink-0 p-1"
              style={{ color: "var(--text-secondary)" }}
            >
              <FeatherIcon
                name={maximized ? "minimize-2" : "maximize-2"}
                size={14}
              />
            </button>
            <button
              ref={closeButtonRef}
              type="button"
              onClick={requestClose}
              aria-label="Close full view"
              data-testid="btn-close-widget-full"
              className="shrink-0 p-1"
              style={{ color: "var(--text-secondary)" }}
            >
              <FeatherIcon name="x" size={16} />
            </button>
          </div>
        </div>

        <div className="flex min-h-0 flex-auto flex-col p-3">
          <WidgetFrame
            widgetId={widget.id}
            valueId={valueId}
            version={version}
            view="full"
            bindingId={bindingId}
            title={title}
            resolvedValue={stagedValue}
            context={context}
            artifacts={artifacts}
            artifactGrantSource={artifactGrantSource}
            hostEditable={hostEditable}
            declaredEditable={fullSpec.editable}
            testId="widget-frame-full"
            onDraftChange={confirmEdits ? (value) => setDraft({ value }) : onDraftChange}
            onEscape={requestClose}
            onRendererFailure={(reason) => {
              onRendererFailure(reason);
              close();
            }}
          />
        </div>

        {confirmEdits && (
          <footer className="flex shrink-0 justify-end gap-2 border-t border-[var(--border-subtle)] px-4 py-2">
            <button type="button" className="control-button" onClick={close}>Cancel</button>
            <button
              type="button"
              className="control-button primary"
              disabled={!stagedValue.hasValue && !stagedValue.hasDefault}
              onClick={() => {
                if (hasChanges || !resolvedValue.hasValue) onDraftChange?.(stagedValue.value);
                close();
              }}
            >
              Accept
            </button>
          </footer>
        )}

        {!maximized && (
          <>
            <div
              className="modal-resize-handle-e"
              onPointerDown={(e) => startResize("e", e)}
              onDoubleClick={resetBounds}
            />
            <div
              className="modal-resize-handle-s"
              onPointerDown={(e) => startResize("s", e)}
              onDoubleClick={resetBounds}
            />
            <div
              className="modal-resize-handle-se"
              onPointerDown={(e) => startResize("se", e)}
              onDoubleClick={resetBounds}
            />
          </>
        )}
      </div>
      {confirmDiscard && (
        <dialog
          ref={discardDialogRef}
          role="alertdialog"
          aria-label="Discard changes?"
          onCancel={(event) => {
            event.preventDefault();
            event.stopPropagation();
            setConfirmDiscard(false);
          }}
          className="m-auto w-96 max-w-[90vw] space-y-3 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 text-[var(--text-primary)] shadow-[var(--shadow-modal)] backdrop:bg-[var(--bg-overlay)]"
        >
          <h2 className="text-sm font-semibold">Discard changes?</h2>
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className="control-button" onClick={() => setConfirmDiscard(false)}>
              Keep editing
            </button>
            <button type="button" className="control-button danger" onClick={close}>
              Discard changes
            </button>
          </div>
        </dialog>
      )}
    </dialog>
  );
}

export interface TypedValueTypeDescriptor {
  id: string;
  version: number;
  json_schema?: Record<string, unknown> | null;
  example?: unknown;
}

export interface TypedValueHostProps {
  label: string;
  bindingId: string;
  valueType: TypedValueTypeDescriptor;
  widget?: WidgetSpec | null;
  /** Optional explicit widget_id when a saved occurrence named an uninstalled/unresolved widget. */
  widgetId?: string | null;
  resolvedValue: ResolvedTypedValue;
  rawText?: string;
  context?: Record<string, unknown>;
  artifacts?: Record<string, WidgetArtifactHandle>;
  artifactGrantSource?: WidgetArtifactGrantSource | null;
  hostEditable: boolean;
  compact?: boolean;
  /** Render full view directly inline (used inside ArtifactPreviewDialog). */
  preferFullInline?: boolean;
  onChange?: (nextValue: unknown, rawText?: string) => void;
  testId?: string;
}

export function TypedValueHost({
  label,
  bindingId,
  valueType,
  widget,
  widgetId,
  resolvedValue,
  rawText,
  context,
  artifacts,
  artifactGrantSource,
  hostEditable,
  compact = false,
  preferFullInline = false,
  onChange,
  testId,
}: TypedValueHostProps) {
  const effectiveTestId = testId ?? `typed-host-${bindingId}`;
  const requestedWidgetId = widget?.id ?? widgetId ?? null;
  const rendererKey = `${requestedWidgetId ?? "none"}@${valueType.id}:v${valueType.version}`;
  const [failure, setFailure] = useState<{ key: string; reason: string } | null>(null);
  const [fullOpen, setFullOpen] = useState(false);
  const openFullBtnRef = useRef<HTMLButtonElement | null>(null);
  const refocusTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (refocusTimerRef.current !== null) {
        window.clearTimeout(refocusTimerRef.current);
      }
    };
  }, []);

  const compatible = isCompatibleWidget(widget, valueType);
  const widgetContext = useMemo(
    () => ({ ...widget?.context, ...context }),
    [widget?.context, context],
  );
  const runtimeFailure = failure?.key === rendererKey ? failure.reason : null;

  const fallbackReason =
    runtimeFailure ??
    (!widget && requestedWidgetId
      ? `Widget '${requestedWidgetId}' is unavailable`
      : widget && !compatible
        ? `Widget '${requestedWidgetId}' does not support ${valueType.id} v${valueType.version}`
        : null);

  const handleFailure = useCallback(
    (reason: string) => {
      setFailure((prev) =>
        prev?.key === rendererKey && prev.reason === reason
          ? prev
          : { key: rendererKey, reason },
      );
    },
    [rendererKey],
  );

  const handleDraftChange = useCallback(
    (nextValue: unknown) => {
      if (!hostEditable) return;
      onChange?.(
        nextValue,
        nextValue !== undefined ? JSON.stringify(nextValue, null, 2) : "",
      );
    },
    [hostEditable, onChange],
  );

  if (!compatible || runtimeFailure !== null) {
    return (
      <TypedSchemaEditor
        schema={valueType.json_schema}
        example={valueType.example}
        resolvedValue={resolvedValue}
        rawText={rawText}
        editable={hostEditable}
        compact={compact}
        fallbackReason={fallbackReason}
        onChange={onChange}
        testId={effectiveTestId}
      />
    );
  }

  const miniSpec = widget.views.mini;
  const fullSpec = widget.views.full;
  const isPresent = resolvedValue.hasValue || resolvedValue.hasDefault;

  if (preferFullInline && fullSpec) {
    return (
      <div data-testid={effectiveTestId} className="w-full">
        <WidgetFrame
          widgetId={widget.id}
          valueId={valueType.id}
          version={valueType.version}
          view="full"
          bindingId={bindingId}
          title={label}
          resolvedValue={resolvedValue}
          context={widgetContext}
          artifacts={artifacts}
          artifactGrantSource={artifactGrantSource}
          hostEditable={hostEditable}
          declaredEditable={fullSpec.editable}
          testId={`${effectiveTestId}-full`}
          onDraftChange={handleDraftChange}
          onRendererFailure={handleFailure}
        />
      </div>
    );
  }

  // Mini-only (or no editable view at all) needs the generic schema editor when editing is allowed
  // and no declared view can edit the value.
  const anyViewEditable = Boolean(miniSpec?.editable || fullSpec?.editable);
  const needsGenericEditorAlongside = hostEditable && !anyViewEditable;

  const openFullButton = fullSpec ? (
    <button
      ref={openFullBtnRef}
      type="button"
      data-testid={`${effectiveTestId}-open-full`}
      onClick={() => setFullOpen(true)}
      className="control-button m-0 h-6 min-h-6 gap-1 px-2 py-0 text-[11px] shrink-0"
    >
      <FeatherIcon name="maximize-2" size={11} />
      <span>Open in full</span>
    </button>
  ) : null;

  return (
    <div data-testid={effectiveTestId} className="space-y-1.5 w-full min-w-0">
      {miniSpec ? (
        <div className="space-y-1">
          <WidgetFrame
            widgetId={widget.id}
            valueId={valueType.id}
            version={valueType.version}
            view="mini"
            bindingId={bindingId}
            title={label}
            resolvedValue={resolvedValue}
            context={widgetContext}
            artifacts={artifacts}
            artifactGrantSource={artifactGrantSource}
            hostEditable={hostEditable}
            declaredEditable={miniSpec.editable}
            testId={`${effectiveTestId}-mini`}
            onDraftChange={handleDraftChange}
            onRendererFailure={handleFailure}
          />
          {openFullButton && (
            <div className="flex items-center justify-end">{openFullButton}</div>
          )}
        </div>
      ) : (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-xs"
          style={{
            borderColor: "var(--border-default)",
            backgroundColor: "var(--bg-panel-secondary)",
          }}
        >
          <span
            data-testid={`${effectiveTestId}-summary`}
            className="min-w-0 truncate font-mono text-[11px]"
            style={{
              color: isPresent ? "var(--text-primary)" : "var(--text-secondary)",
            }}
            title={summarizeTypedValue(resolvedValue.value, isPresent)}
          >
            {summarizeTypedValue(resolvedValue.value, isPresent)}
          </span>
          {openFullButton}
          <p className="w-full text-[var(--text-secondary)]">
            Inline preview is unavailable. Select Open in full to view this widget.
          </p>
        </div>
      )}

      {needsGenericEditorAlongside && (
        <TypedSchemaEditor
          schema={valueType.json_schema}
          example={valueType.example}
          resolvedValue={resolvedValue}
          rawText={rawText}
          editable={true}
          compact={compact}
          onChange={onChange}
          testId={`${effectiveTestId}-generic-editor`}
        />
      )}

      {fullOpen && fullSpec && (
        <WidgetFullDialog
          key={bindingId}
          title={label}
          widget={widget}
          valueId={valueType.id}
          version={valueType.version}
          bindingId={bindingId}
          resolvedValue={resolvedValue}
          context={widgetContext}
          artifacts={artifacts}
          artifactGrantSource={artifactGrantSource}
          hostEditable={hostEditable}
          onDraftChange={handleDraftChange}
          onRendererFailure={handleFailure}
          onClose={() => {
            setFullOpen(false);
            if (refocusTimerRef.current !== null) {
              window.clearTimeout(refocusTimerRef.current);
            }
            refocusTimerRef.current = window.setTimeout(() => {
              refocusTimerRef.current = null;
              openFullBtnRef.current?.focus();
            }, 0);
          }}
        />
      )}
    </div>
  );
}
