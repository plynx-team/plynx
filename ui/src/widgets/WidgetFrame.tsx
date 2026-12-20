import { useEffect, useMemo, useRef, useState } from "react";
import { fetchWidgetBundle } from "../api/client";
import type { WidgetAssetBundle, WidgetViewName } from "../api/types.gen";
import { useResolvedTheme } from "../theme";
import {
  WIDGET_PROTOCOL,
  buildWidgetSrcDoc,
  parseWidgetToHostMessage,
  type HostToWidgetMessage,
  type ResolvedTypedValue,
  type WidgetArtifactHandle,
  type WidgetHostStatePayload,
} from "./protocol";

export const WIDGET_READY_TIMEOUT_MS = 5000;

export interface WidgetFrameProps {
  widgetId: string;
  valueId: string;
  version: number;
  view: WidgetViewName;
  bindingId: string;
  title: string;
  resolvedValue: ResolvedTypedValue;
  context?: Record<string, unknown>;
  artifacts?: Record<string, WidgetArtifactHandle>;
  hostEditable: boolean;
  declaredEditable: boolean;
  compact?: boolean;
  testId?: string;
  onDraftChange?: (nextValue: unknown) => void;
  onRendererFailure: (reason: string) => void;
}

function makeInstanceId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `inst_${Math.random().toString(36).slice(2)}_${Date.now()}`;
}

export function WidgetFrame({
  widgetId,
  valueId,
  version,
  view,
  bindingId,
  title,
  resolvedValue,
  context = {},
  artifacts = {},
  hostEditable,
  declaredEditable,
  compact = false,
  testId,
  onDraftChange,
  onRendererFailure,
}: WidgetFrameProps) {
  const theme = useResolvedTheme();
  const initialThemeRef = useRef(theme);
  const [bundle, setBundle] = useState<WidgetAssetBundle | null>(null);
  const [ready, setReady] = useState(false);

  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const isReadyRef = useRef(false);
  const onDraftChangeRef = useRef(onDraftChange);
  onDraftChangeRef.current = onDraftChange;
  const onFailureRef = useRef(onRendererFailure);
  onFailureRef.current = onRendererFailure;

  const effectiveEditable = Boolean(
    hostEditable && declaredEditable && (bundle ? bundle.editable : true),
  );
  const effectiveEditableRef = useRef(effectiveEditable);
  effectiveEditableRef.current = effectiveEditable;

  const currentPayload: WidgetHostStatePayload = useMemo(
    () => ({
      value: resolvedValue.value,
      has_value: resolvedValue.hasValue,
      default_value: resolvedValue.defaultValue,
      has_default: resolvedValue.hasDefault,
      context,
      view,
      editable: effectiveEditable,
      theme,
      artifacts,
    }),
    [resolvedValue, context, view, effectiveEditable, theme, artifacts],
  );

  const latestPayloadRef = useRef<WidgetHostStatePayload>(currentPayload);
  latestPayloadRef.current = currentPayload;

  const lastSentSnapshotRef = useRef<string>("");

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setBundle(null);
    setReady(false);
    isReadyRef.current = false;

    fetchWidgetBundle(widgetId, view, valueId, version, controller.signal)
      .then((loaded) => {
        if (!active || controller.signal.aborted) return;
        initialThemeRef.current = latestPayloadRef.current.theme;
        setBundle(loaded);
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        const message = err instanceof Error ? err.message : String(err);
        onFailureRef.current(message);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [widgetId, view, valueId, version]);

  const mountSession = useMemo(() => {
    if (!bundle) return null;
    const instanceId = makeInstanceId();
    const srcDoc = buildWidgetSrcDoc(
      bundle,
      instanceId,
      bindingId,
      initialThemeRef.current,
    );
    return { instanceId, srcDoc };
  }, [bundle, bindingId]);

  useEffect(() => {
    if (!mountSession) return;
    const { instanceId } = mountSession;
    const mountedFrame = iframeRef.current;
    isReadyRef.current = false;
    setReady(false);
    lastSentSnapshotRef.current = "";

    const postToFrame = (message: HostToWidgetMessage) => {
      const targetWindow = mountedFrame?.contentWindow;
      if (!targetWindow) return;
      try {
        targetWindow.postMessage(message, "*");
      } catch {
        // Frame may already be detached
      }
    };

    const readyTimer = window.setTimeout(() => {
      if (!isReadyRef.current) {
        onFailureRef.current("Widget timed out before ready");
      }
    }, WIDGET_READY_TIMEOUT_MS);

    const handleMessage = (event: MessageEvent) => {
      if (
        !mountedFrame ||
        !mountedFrame.contentWindow ||
        event.source !== mountedFrame.contentWindow
      ) {
        return;
      }
      const parsed = parseWidgetToHostMessage(event.data, instanceId, bindingId);
      if (!parsed) return;

      if (parsed.type === "error") {
        window.clearTimeout(readyTimer);
        isReadyRef.current = false;
        onFailureRef.current(parsed.message);
        return;
      }

      if (parsed.type === "ready") {
        if (isReadyRef.current) return;
        window.clearTimeout(readyTimer);
        isReadyRef.current = true;
        setReady(true);
        const initPayload = latestPayloadRef.current;
        lastSentSnapshotRef.current = JSON.stringify({
          value: initPayload.value,
          has_value: initPayload.has_value,
          editable: initPayload.editable,
          theme: initPayload.theme,
        });
        postToFrame({
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: bindingId,
          type: "init",
          payload: initPayload,
        });
        return;
      }

      if (parsed.type === "draft") {
        if (!effectiveEditableRef.current) {
          return;
        }
        const snap = latestPayloadRef.current;
        lastSentSnapshotRef.current = JSON.stringify({
          value: parsed.value,
          has_value: true,
          editable: snap.editable,
          theme: snap.theme,
        });
        onDraftChangeRef.current?.(parsed.value);
      }
    };

    window.addEventListener("message", handleMessage);

    return () => {
      window.clearTimeout(readyTimer);
      window.removeEventListener("message", handleMessage);
      isReadyRef.current = false;
      if (mountedFrame?.contentWindow) {
        try {
          mountedFrame.contentWindow.postMessage(
            {
              protocol: WIDGET_PROTOCOL,
              instance_id: instanceId,
              binding_id: bindingId,
              type: "teardown",
            } satisfies HostToWidgetMessage,
            "*",
          );
        } catch {
          // Ignore teardown message errors on detached windows
        }
      }
      if (mountedFrame) {
        try {
          mountedFrame.srcdoc = "";
          mountedFrame.removeAttribute("srcdoc");
        } catch {
          // Ignore DOM cleanup errors
        }
      }
    };
  }, [mountSession, bindingId]);

  useEffect(() => {
    if (!mountSession || !isReadyRef.current) return;
    const nextSnapshot = JSON.stringify({
      value: currentPayload.value,
      has_value: currentPayload.has_value,
      editable: currentPayload.editable,
      theme: currentPayload.theme,
    });
    if (nextSnapshot === lastSentSnapshotRef.current) return;
    lastSentSnapshotRef.current = nextSnapshot;
    const targetWindow = iframeRef.current?.contentWindow;
    if (!targetWindow) return;
    try {
      targetWindow.postMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: mountSession.instanceId,
          binding_id: bindingId,
          type: "update",
          payload: currentPayload,
        } satisfies HostToWidgetMessage,
        "*",
      );
    } catch {
      // Ignore update errors if frame detached
    }
  }, [mountSession, bindingId, currentPayload]);

  const heightClass =
    view === "full"
      ? "h-[360px] min-h-[260px]"
      : compact
        ? "h-[52px]"
        : "h-[46px]";

  return (
    <div
      data-testid={testId ?? `widget-frame-container-${view}`}
      data-widget-id={widgetId}
      data-widget-view={view}
      data-widget-ready={ready ? "true" : "false"}
      data-widget-editable={effectiveEditable ? "true" : "false"}
      className="w-full overflow-hidden rounded border"
      style={{
        borderColor: "var(--border-default)",
        backgroundColor: "var(--bg-panel-secondary)",
      }}
    >
      {!mountSession ? (
        <div
          role="status"
          className="px-2.5 py-2 text-[11px]"
          style={{ color: "var(--text-tertiary)" }}
        >
          Loading widget…
        </div>
      ) : (
        <iframe
          ref={iframeRef}
          data-testid={testId ? `${testId}-iframe` : `widget-iframe-${view}`}
          data-instance-id={mountSession.instanceId}
          data-binding-id={bindingId}
          title={`${title} (${view} widget)`}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          srcDoc={mountSession.srcDoc}
          className={`block w-full border-0 ${heightClass}`}
        />
      )}
    </div>
  );
}
