import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createReviewArtifactGrants, fetchWidgetBundle } from "../api/client";
import type {
  ArtifactGrantsResponse,
  WidgetAssetBundle,
  WidgetViewName,
} from "../api/types.gen";
import { useResolvedTheme } from "../theme";
import {
  WIDGET_PROTOCOL,
  buildWidgetSrcDoc,
  mergeArtifactGrants,
  parseWidgetToHostMessage,
  resolveArtifactGrantCspScope,
  type HostToWidgetMessage,
  type ResolvedTypedValue,
  type WidgetArtifactGrantSource,
  type WidgetArtifactHandle,
  type WidgetHostStatePayload,
} from "./protocol";
import { readWidgetStyling, type WidgetStyling } from "./widgetTheme";

const EMPTY_RECORD: Record<string, unknown> = {};
const EMPTY_ARTIFACTS: Record<string, WidgetArtifactHandle> = {};

export const WIDGET_READY_TIMEOUT_MS = 5000;

type WidgetState = Omit<WidgetHostStatePayload, "styling">;
type WidgetSnapshot = Pick<
  WidgetState,
  | "value"
  | "has_value"
  | "default_value"
  | "has_default"
  | "context"
  | "editable"
  | "theme"
  | "artifacts"
>;

function snapshot({
  value,
  has_value,
  default_value,
  has_default,
  context,
  editable,
  theme,
  artifacts,
}: WidgetState): WidgetSnapshot {
  return { value, has_value, default_value, has_default, context, editable, theme, artifacts };
}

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
  artifactGrantSource?: WidgetArtifactGrantSource | null;
  hostEditable: boolean;
  declaredEditable: boolean;
  testId?: string;
  onDraftChange?: (nextValue: unknown) => void;
  onEscape?: () => void;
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
  context = EMPTY_RECORD,
  artifacts = EMPTY_ARTIFACTS,
  artifactGrantSource = null,
  hostEditable,
  declaredEditable,
  testId,
  onDraftChange,
  onEscape,
  onRendererFailure,
}: WidgetFrameProps) {
  const theme = useResolvedTheme();
  const [loaded, setLoaded] = useState<{
    bundle: WidgetAssetBundle;
    theme: WidgetState["theme"];
    styling: WidgetStyling;
    artifactGrantCspScope: string | null;
  } | null>(null);
  const [grantResponse, setGrantResponse] = useState<ArtifactGrantsResponse | null>(
    null,
  );
  const [ready, setReady] = useState(false);
  const [contentHeight, setContentHeight] = useState<number>();

  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const isReadyRef = useRef(false);
  const onDraftChangeRef = useRef(onDraftChange);
  onDraftChangeRef.current = onDraftChange;
  const onEscapeRef = useRef(onEscape);
  onEscapeRef.current = onEscape;
  const onFailureRef = useRef(onRendererFailure);
  onFailureRef.current = onRendererFailure;

  const declaredPortsKey = useMemo(
    () => Object.keys(artifacts).sort().join(","),
    [artifacts],
  );
  const grantRunId = artifactGrantSource?.runId ?? null;
  const grantOccurrenceId = artifactGrantSource?.occurrenceId ?? null;
  const hasGrantScope = Boolean(grantRunId && grantOccurrenceId && declaredPortsKey);
  const currentOrigin =
    typeof window !== "undefined" ? window.location.origin : null;

  const effectiveArtifacts = useMemo(
    () => mergeArtifactGrants(artifacts, grantResponse, currentOrigin),
    [artifacts, grantResponse, currentOrigin],
  );

  const effectiveEditable = Boolean(
    hostEditable && declaredEditable && (loaded?.bundle.editable ?? true),
  );
  const effectiveEditableRef = useRef(effectiveEditable);
  effectiveEditableRef.current = effectiveEditable;

  const currentPayload: WidgetState = useMemo(
    () => ({
      value: resolvedValue.value,
      has_value: resolvedValue.hasValue,
      default_value: resolvedValue.defaultValue,
      has_default: resolvedValue.hasDefault,
      context,
      view,
      editable: effectiveEditable,
      theme,
      artifacts: effectiveArtifacts,
    }),
    [resolvedValue, context, view, effectiveEditable, theme, effectiveArtifacts],
  );

  const latestPayloadRef = useRef(currentPayload);
  latestPayloadRef.current = currentPayload;

  const lastSentSnapshotRef = useRef<WidgetSnapshot | null>(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoaded(null);
    setReady(false);
    isReadyRef.current = false;

    fetchWidgetBundle(widgetId, view, valueId, version, controller.signal)
      .then((bundle) => {
        if (!active || controller.signal.aborted) return;
        const activeTheme = latestPayloadRef.current.theme;
        setLoaded({
          bundle,
          theme: activeTheme,
          styling: readWidgetStyling(activeTheme),
          artifactGrantCspScope: hasGrantScope
            ? resolveArtifactGrantCspScope(
                typeof window !== "undefined" ? window.location.origin : null,
              )
            : null,
        });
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
  }, [widgetId, view, valueId, version, hasGrantScope]);

  useEffect(() => {
    if (!grantRunId || !grantOccurrenceId || !declaredPortsKey) {
      setGrantResponse(null);
      return;
    }
    let active = true;
    const controller = new AbortController();
    const ports = declaredPortsKey.split(",");
    createReviewArtifactGrants(
      grantRunId,
      grantOccurrenceId,
      ports,
      controller.signal,
    )
      .then((grants) => {
        if (!active || controller.signal.aborted) return;
        setGrantResponse(grants);
      })
      .catch(() => {
        if (!active || controller.signal.aborted) return;
        setGrantResponse(null);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [grantRunId, grantOccurrenceId, declaredPortsKey]);

  const forwardEscape = Boolean(onEscape);
  const mountSession = useMemo(() => {
    if (!loaded) return null;
    const instanceId = makeInstanceId();
    const srcDoc = buildWidgetSrcDoc(
      loaded.bundle,
      instanceId,
      bindingId,
      loaded.theme,
      loaded.styling,
      { artifactGrantCspScope: loaded.artifactGrantCspScope, forwardEscape },
    );
    return { instanceId, srcDoc };
  }, [loaded, bindingId, forwardEscape]);

  useLayoutEffect(() => {
    if (!mountSession) return;
    const { instanceId } = mountSession;
    const mountedFrame = iframeRef.current;
    isReadyRef.current = false;
    setReady(false);
    setContentHeight(undefined);
    lastSentSnapshotRef.current = null;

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

    const renewController = new AbortController();
    let renewInFlight = false;

    const handleMessage = (event: MessageEvent) => {
      if (
        !mountedFrame ||
        !mountedFrame.contentWindow ||
        event.origin !== "null" ||
        event.source !== mountedFrame.contentWindow
      ) {
        return;
      }
      const parsed = parseWidgetToHostMessage(event.data, instanceId, bindingId);
      if (!parsed) return;

      if (parsed.type === "escape") {
        onEscapeRef.current?.();
        return;
      }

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
        lastSentSnapshotRef.current = snapshot(initPayload);
        postToFrame({
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: bindingId,
          type: "init",
          payload: { ...initPayload, styling: readWidgetStyling(initPayload.theme) },
        });
        return;
      }

      if (parsed.type === "resize") {
        if (isReadyRef.current) setContentHeight(parsed.height);
        return;
      }

      if (parsed.type === "renew_artifacts") {
        const ports = declaredPortsKey ? declaredPortsKey.split(",") : [];
        if (
          !grantRunId ||
          !grantOccurrenceId ||
          ports.length === 0 ||
          renewInFlight
        ) {
          return;
        }
        renewInFlight = true;
        createReviewArtifactGrants(
          grantRunId,
          grantOccurrenceId,
          ports,
          renewController.signal,
        )
          .then((nextGrants) => {
            if (!renewController.signal.aborted) {
              setGrantResponse(nextGrants);
            }
          })
          .catch(() => {
            if (!renewController.signal.aborted) setGrantResponse(null);
          })
          .finally(() => {
            renewInFlight = false;
          });
        return;
      }

      if (parsed.type === "draft") {
        if (!effectiveEditableRef.current) {
          return;
        }
        const lastSent = lastSentSnapshotRef.current;
        if (lastSent) {
          // Suppress the draft echo while keeping any pending host theme or permission update.
          lastSentSnapshotRef.current = { ...lastSent, value: parsed.value, has_value: true };
        }
        onDraftChangeRef.current?.(parsed.value);
      }
    };

    window.addEventListener("message", handleMessage);

    return () => {
      renewController.abort();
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
  }, [mountSession, bindingId, grantRunId, grantOccurrenceId, declaredPortsKey]);

  useEffect(() => {
    if (!mountSession || !isReadyRef.current) return;
    const nextSnapshot = snapshot(currentPayload);
    if (JSON.stringify(nextSnapshot) === JSON.stringify(lastSentSnapshotRef.current)) return;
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
          payload: { ...currentPayload, styling: readWidgetStyling(currentPayload.theme) },
        } satisfies HostToWidgetMessage,
        "*",
      );
    } catch {
      // Ignore update errors if frame detached
    }
  }, [mountSession, bindingId, currentPayload]);

  const height = view === "mini"
    ? `clamp(24px, ${contentHeight ?? 56}px, 128px)`
    : `min(90dvh, max(24px, ${contentHeight ?? 440}px))`;

  return (
    <div
      data-testid={testId ?? `widget-frame-container-${view}`}
      data-widget-id={widgetId}
      data-widget-view={view}
      data-widget-ready={ready ? "true" : "false"}
      data-widget-editable={effectiveEditable ? "true" : "false"}
      className="flex w-full min-h-0 flex-col overflow-hidden rounded border"
      style={{
        height: `calc(${height} + 2px)`,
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
          className="block min-h-0 w-full flex-1 border-0"
        />
      )}
    </div>
  );
}
