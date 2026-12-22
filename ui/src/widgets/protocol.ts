import type {
  ArtifactGrantsResponse,
  ValueTypeSpec,
  WidgetAssetBundle,
  WidgetSpec,
  WidgetViewName,
} from "../api/types.gen";
import { displayValue } from "../utils/displayValue";
import widgetBaseCss from "./widgetBase.v1.css?raw";
import { WIDGET_STYLE_VERSION, type WidgetStyling } from "./widgetTheme";

export const WIDGET_PROTOCOL = "plynx.widget.v1" as const;
export const MAX_WIDGET_DRAFT_BYTES = 1024 * 1024;

export const WIDGET_FRAME_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
  "img-src data: blob:; media-src data: blob:; connect-src 'none'; " +
  "form-action 'none'; base-uri 'none'; frame-src 'none'";

const CSP_AUTHORITY_RE = /^(?:\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.-]+)(?::[0-9]+)?$/;

export function resolveArtifactGrantCspScope(origin?: string | null): string | null {
  if (!origin) return null;
  try {
    const parsed = new URL(origin);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (!CSP_AUTHORITY_RE.test(parsed.host)) return null;
    return `${parsed.origin}/api/v1/artifact-grants/`;
  } catch {
    return null;
  }
}

export function buildWidgetFrameCsp(artifactGrantCspScope?: string | null): string {
  if (!artifactGrantCspScope) return WIDGET_FRAME_CSP;
  return (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
    `img-src data: blob: ${artifactGrantCspScope}; ` +
    `media-src data: blob: ${artifactGrantCspScope}; ` +
    "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'"
  );
}

export interface WidgetArtifactGrantSource {
  runId: string;
  occurrenceId: string;
}

export interface WidgetArtifactHandle {
  port: string;
  kind: "file" | "directory";
  filename?: string;
  sha256?: string;
  tree_sha256?: string;
  size_bytes?: number;
  media?: string | null;
  url?: string;
  entry_url_prefix?: string;
  expires_at?: number;
  entries?: ReadonlyArray<{
    path: string;
    sha256: string;
    size_bytes: number;
    media?: string | null;
    url?: string;
  }>;
}

export interface WidgetHostStatePayload {
  value: unknown;
  has_value: boolean;
  default_value: unknown;
  has_default: boolean;
  context: Record<string, unknown>;
  view: WidgetViewName;
  editable: boolean;
  theme: "day" | "night";
  styling: WidgetStyling;
  artifacts: Record<string, WidgetArtifactHandle>;
}

export type HostToWidgetMessage =
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "init" | "update";
      payload: WidgetHostStatePayload;
    }
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "teardown";
    };

export type WidgetToHostMessage =
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "ready" | "renew_artifacts" | "escape";
    }
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "resize";
      height: number;
    }
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "draft";
      value: unknown;
    }
  | {
      protocol: typeof WIDGET_PROTOCOL;
      instance_id: string;
      binding_id: string;
      type: "error";
      message: string;
    };

export interface ResolvedTypedValue {
  value: unknown;
  hasValue: boolean;
  defaultValue: unknown;
  hasDefault: boolean;
}

/**
 * Resolve saved or draft values before defaults using strict presence,
 * preserving false, zero, empty strings, and empty collections.
 */
export function resolvePresentValue(options: {
  hasSaved: boolean;
  savedValue: unknown;
  hasDefault: boolean;
  defaultValue: unknown;
}): ResolvedTypedValue {
  const { hasSaved, savedValue, hasDefault, defaultValue } = options;
  if (hasSaved) {
    return {
      value: savedValue,
      hasValue: true,
      defaultValue: hasDefault ? defaultValue : null,
      hasDefault,
    };
  }
  if (hasDefault) {
    return {
      value: defaultValue,
      hasValue: false,
      defaultValue,
      hasDefault: true,
    };
  }
  return {
    value: null,
    hasValue: false,
    defaultValue: null,
    hasDefault: false,
  };
}

function hasNonFiniteNumbers(value: unknown, seen: Set<object>): boolean {
  if (typeof value === "number") return !Number.isFinite(value);
  if (typeof value === "bigint" || typeof value === "function" || typeof value === "symbol") {
    return true;
  }
  if (value === null || typeof value !== "object") return false;
  if (seen.has(value)) return true;
  seen.add(value);
  if (Array.isArray(value)) {
    return value.some((item) => hasNonFiniteNumbers(item, seen));
  }
  const proto = Object.getPrototypeOf(value);
  if (proto !== Object.prototype && proto !== null) return true;
  return Object.values(value).some(
    (entry) => entry === undefined || hasNonFiniteNumbers(entry, seen),
  );
}

export function isValidWidgetDraftValue(value: unknown): boolean {
  if (value === undefined) return false;
  if (hasNonFiniteNumbers(value, new Set())) return false;
  try {
    const serialized = JSON.stringify(value);
    if (typeof serialized !== "string") return false;
    if (serialized.length > MAX_WIDGET_DRAFT_BYTES) return false;
    if (serialized.length * 3 <= MAX_WIDGET_DRAFT_BYTES) return true;
    return new TextEncoder().encode(serialized).byteLength <= MAX_WIDGET_DRAFT_BYTES;
  } catch {
    return false;
  }
}

export function parseWidgetToHostMessage(
  raw: unknown,
  expectedInstanceId: string,
  expectedBindingId: string,
): WidgetToHostMessage | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const record = raw as Record<string, unknown>;
  if (record.protocol !== WIDGET_PROTOCOL) return null;
  if (record.instance_id !== expectedInstanceId) return null;
  if (record.binding_id !== expectedBindingId) return null;
  const msgType = record.type;
  if (msgType === "ready" || msgType === "renew_artifacts" || msgType === "escape") {
    return {
      protocol: WIDGET_PROTOCOL,
      instance_id: expectedInstanceId,
      binding_id: expectedBindingId,
      type: msgType,
    };
  }
  if (msgType === "resize") {
    const { height } = record;
    if (typeof height !== "number" || !Number.isSafeInteger(height) || height < 0) return null;
    return {
      protocol: WIDGET_PROTOCOL,
      instance_id: expectedInstanceId,
      binding_id: expectedBindingId,
      type: "resize",
      height,
    };
  }
  if (msgType === "error") {
    if (typeof record.message !== "string" || !record.message.trim()) return null;
    return {
      protocol: WIDGET_PROTOCOL,
      instance_id: expectedInstanceId,
      binding_id: expectedBindingId,
      type: "error",
      message: record.message,
    };
  }
  if (msgType === "draft") {
    if (!Object.hasOwn(record, "value")) return null;
    if (!isValidWidgetDraftValue(record.value)) return null;
    return {
      protocol: WIDGET_PROTOCOL,
      instance_id: expectedInstanceId,
      binding_id: expectedBindingId,
      type: "draft",
      value: record.value,
    };
  }
  return null;
}

export function isCompatibleWidget(
  widget: WidgetSpec | null | undefined,
  valueType: Pick<ValueTypeSpec, "id" | "version"> | null | undefined,
): widget is WidgetSpec {
  if (!widget || !valueType) return false;
  if (widget.value_id !== valueType.id) return false;
  if (!Array.isArray(widget.versions) || !widget.versions.includes(valueType.version)) {
    return false;
  }
  return Boolean(widget.views?.mini || widget.views?.full);
}

export function extractAllowedArtifacts(
  rawSources: unknown,
): Record<string, WidgetArtifactHandle> {
  if (!rawSources || typeof rawSources !== "object" || Array.isArray(rawSources)) {
    return {};
  }
  const handles: Record<string, WidgetArtifactHandle> = {};
  for (const [port, descriptor] of Object.entries(rawSources as Record<string, unknown>)) {
    if (!descriptor || typeof descriptor !== "object" || Array.isArray(descriptor)) {
      continue;
    }
    const item = descriptor as Record<string, unknown>;
    if (item.kind !== "file" && item.kind !== "directory" && item.kind !== "file_uri") continue;
    const handle: WidgetArtifactHandle = {
      port,
      kind: item.kind === "file_uri" ? "file" : item.kind,
    };
    if (item.kind === "file_uri" && typeof item.filename === "string") handle.filename = item.filename;
    if (typeof item.path === "string" && item.kind === "file") {
      const base = item.path.split("/").pop();
      if (base) handle.filename = base;
    }
    if (typeof item.sha256 === "string") handle.sha256 = item.sha256;
    if (typeof item.tree_sha256 === "string") handle.tree_sha256 = item.tree_sha256;
    if (typeof item.size_bytes === "number") handle.size_bytes = item.size_bytes;
    if (typeof item.media === "string" || item.media === null) handle.media = item.media;
    if (Array.isArray(item.entries)) {
      handle.entries = item.entries
        .filter(
          (entry): entry is { path: string; sha256: string; size_bytes: number } =>
            Boolean(
              entry &&
                typeof entry === "object" &&
                typeof (entry as Record<string, unknown>).path === "string" &&
                typeof (entry as Record<string, unknown>).sha256 === "string" &&
                typeof (entry as Record<string, unknown>).size_bytes === "number",
            ),
        )
        .map((entry) => ({
          path: entry.path,
          sha256: entry.sha256,
          size_bytes: entry.size_bytes,
        }));
    }
    handles[port] = handle;
  }
  return handles;
}

function resolveGrantUrl(rawUrl: string, origin?: string | null): string {
  if (!origin) return rawUrl;
  try {
    const base = new URL(origin);
    if (base.protocol !== "http:" && base.protocol !== "https:") return rawUrl;
    return new URL(rawUrl, base).toString();
  } catch {
    return rawUrl;
  }
}

export function mergeArtifactGrants(
  declared: Record<string, WidgetArtifactHandle>,
  grantsResponse: ArtifactGrantsResponse | null | undefined,
  origin?: string | null,
): Record<string, WidgetArtifactHandle> {
  if (!grantsResponse) return declared;
  const merged: Record<string, WidgetArtifactHandle> = {};
  for (const [port, baseHandle] of Object.entries(declared)) {
    const grant = grantsResponse.grants?.[port];
    if (!grant || grant.kind !== baseHandle.kind) {
      merged[port] = baseHandle;
      continue;
    }
    const nextHandle: WidgetArtifactHandle = {
      ...baseHandle,
      expires_at: grant.expires_at,
    };
    if (grant.filename) nextHandle.filename = grant.filename;
    if (grant.media !== undefined) nextHandle.media = grant.media;
    if (typeof grant.url === "string") {
      nextHandle.url = resolveGrantUrl(grant.url, origin);
    }
    if (typeof grant.entry_url_prefix === "string") {
      nextHandle.entry_url_prefix = resolveGrantUrl(grant.entry_url_prefix, origin);
    }
    if (Array.isArray(grant.entries)) {
      nextHandle.entries = grant.entries.map((entry) => ({
        path: entry.path,
        sha256: entry.sha256,
        size_bytes: entry.size_bytes,
        media: entry.media,
        url: resolveGrantUrl(entry.url, origin),
      }));
    }
    merged[port] = nextHandle;
  }
  return merged;
}

function summarizeFieldValue(value: unknown): string {
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    if (value.every((item) => item === null || typeof item !== "object")) {
      const preview = value.slice(0, 3).map(displayValue).join(", ");
      return value.length > 3 ? `[${preview}, …]` : `[${preview}]`;
    }
    return `${value.length} ${value.length === 1 ? "item" : "items"}`;
  }
  if (value && typeof value === "object") {
    const keys = Object.keys(value as Record<string, unknown>);
    if (keys.length === 0) return "{}";
    return `{${keys.slice(0, 2).join(", ")}${keys.length > 2 ? ", …" : ""}}`;
  }
  const formatted = displayValue(value);
  return formatted.length > 32 ? `${formatted.slice(0, 29)}...` : formatted;
}

export function summarizeTypedValue(
  value: unknown,
  isPresent: boolean,
): string {
  if (!isPresent || value === undefined) return "Unset";
  if (value === null) return "Null";
  if (typeof value === "object" && !Array.isArray(value)) {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return "{}";
    const shown = entries
      .slice(0, 4)
      .map(([key, fieldVal]) => `${key}: ${summarizeFieldValue(fieldVal)}`);
    if (entries.length > 4) {
      shown.push(`+${entries.length - 4} more`);
    }
    return shown.join(" · ");
  }
  return summarizeFieldValue(value);
}

function escapeInlineTagClose(source: string, tagName: "script" | "style"): string {
  const pattern = new RegExp(`<\\/${tagName}`, "gi");
  return source.replace(pattern, `<\\/${tagName}`);
}

export function buildWidgetSrcDoc(
  bundle: WidgetAssetBundle,
  instanceId: string,
  bindingId: string,
  theme: "day" | "night",
  styling: WidgetStyling,
  options?: { artifactGrantCspScope?: string | null; forwardEscape?: boolean },
): string {
  const frameCsp = buildWidgetFrameCsp(options?.artifactGrantCspScope);
  const configJson = escapeInlineTagClose(
    JSON.stringify({
      protocol: WIDGET_PROTOCOL,
      instance_id: instanceId,
      binding_id: bindingId,
      forward_escape: options?.forwardEscape ?? false,
    }),
    "script",
  );
  const styleBlock = bundle.css
    ? `<style id="plynx-widget-css">\n${escapeInlineTagClose(bundle.css, "style")}\n</style>`
    : "";
  const packScriptBlock = bundle.js
    ? `<script id="plynx-widget-js">\n${escapeInlineTagClose(bundle.js, "script")}\n</script>`
    : "";

  const bootstrapScript = `
(function () {
  "use strict";
  var cfg = ${configJson};
  applyTheme(${JSON.stringify(theme)}, ${JSON.stringify(styling)});
  var initListeners = [];
  var updateListeners = [];
  var teardownListeners = [];
  var latestState = null;
  var initialized = false;
  var readySent = false;
  var deferred = false;
  var failed = false;
  var tornDown = false;
  var sizeObserver;
  var sizeElement;
  var lastHeight;

  if (cfg.forward_escape) {
    window.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || event.defaultPrevented || tornDown) return;
      event.preventDefault();
      post("escape");
    });
  }

  function deepFreeze(obj) {
    if (!obj || typeof obj !== "object" || Object.isFrozen(obj)) return obj;
    Object.freeze(obj);
    Object.keys(obj).forEach(function (key) {
      deepFreeze(obj[key]);
    });
    return obj;
  }

  function post(type, extra) {
    if (tornDown && type !== "error") return;
    var msg = Object.assign(
      {
        protocol: cfg.protocol,
        instance_id: cfg.instance_id,
        binding_id: cfg.binding_id,
        type: type,
      },
      extra || {}
    );
    window.parent.postMessage(msg, "*");
  }

  function releaseMedia() {
    var mediaNodes = document.querySelectorAll("audio, video");
    for (var i = 0; i < mediaNodes.length; i += 1) {
      var el = mediaNodes[i];
      try {
        el.pause();
        el.removeAttribute("src");
        var sources = el.querySelectorAll("source");
        for (var j = 0; j < sources.length; j += 1) {
          sources[j].removeAttribute("src");
        }
        el.load();
      } catch (_err) {
        // Ignore media release errors during teardown
      }
    }
  }

  function runTeardown() {
    if (tornDown) return;
    tornDown = true;
    if (sizeObserver) sizeObserver.disconnect();
    for (var i = 0; i < teardownListeners.length; i += 1) {
      try {
        teardownListeners[i]();
      } catch (_err) {
        // Ignore cleanup callback errors
      }
    }
    releaseMedia();
  }

  function observeHeight() {
    if (sizeObserver) sizeObserver.disconnect();
    var body = document.body;
    var element = sizeElement || body;
    var root = document.documentElement;
    sizeObserver = new ResizeObserver(function () {
      if (failed || tornDown) return;
      var frameStyle = getComputedStyle(root);
      if (!sizeElement && frameStyle.getPropertyValue("--plynx-widget-sizing").trim() === "viewport") return;
      var padding = parseFloat(frameStyle.paddingTop) + parseFloat(frameStyle.paddingBottom);
      if (element !== body) {
        var bodyStyle = getComputedStyle(body);
        padding += parseFloat(bodyStyle.paddingTop) + parseFloat(bodyStyle.paddingBottom);
      }
      var horizontalScrollbar = window.innerHeight - root.clientHeight;
      var height = Math.ceil(element.getBoundingClientRect().height + padding + horizontalScrollbar);
      if (height === lastHeight) return;
      lastHeight = height;
      post("resize", { height: height });
    });
    sizeObserver.observe(element, { box: "border-box" });
    sizeObserver.observe(root, { box: "border-box" });
  }

  function applyTheme(theme, styling) {
    var root = document.documentElement;
    root.dataset.theme = theme;
    root.style.colorScheme = styling.color_scheme;
    Object.keys(styling.tokens).forEach(function (name) {
      root.style.setProperty(name, styling.tokens[name]);
    });
  }

  function preparePayload(payload) {
    var state = Object.assign({}, payload, {
      context: deepFreeze(Object.assign({}, payload.context || {})),
      artifacts: deepFreeze(Object.assign({}, payload.artifacts || {})),
      styling: deepFreeze(payload.styling),
    });
    return Object.freeze(state);
  }

  window.addEventListener("error", function (event) {
    failed = true;
    var message = (event && event.message) ? String(event.message) : "Widget script error";
    post("error", { message: message });
  });

  window.addEventListener("unhandledrejection", function (event) {
    failed = true;
    var reason = event && event.reason;
    var message = reason instanceof Error ? reason.message : String(reason || "Unhandled widget rejection");
    post("error", { message: message });
  });

  window.addEventListener("pagehide", runTeardown);

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent) return;
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.protocol !== cfg.protocol) return;
    if (data.instance_id !== cfg.instance_id || data.binding_id !== cfg.binding_id) return;

    if (data.type === "teardown") {
      runTeardown();
      return;
    }

    if ((data.type === "init" || data.type === "update") && data.payload && typeof data.payload === "object") {
      applyTheme(data.payload.theme, data.payload.styling);
      latestState = preparePayload(data.payload);
      if (!initialized) {
        initialized = true;
        for (var i = 0; i < initListeners.length; i += 1) {
          initListeners[i](latestState);
        }
        if (!sizeObserver) observeHeight();
      } else {
        for (var j = 0; j < updateListeners.length; j += 1) {
          updateListeners[j](latestState);
        }
      }
    }
  });

  var bridge = Object.freeze({
    protocol: cfg.protocol,
    instanceId: cfg.instance_id,
    bindingId: cfg.binding_id,
    onInit: function (fn) {
      if (typeof fn === "function") {
        initListeners.push(fn);
        if (initialized && latestState !== null) fn(latestState);
      }
    },
    onUpdate: function (fn) {
      if (typeof fn === "function") updateListeners.push(fn);
    },
    onTeardown: function (fn) {
      if (typeof fn === "function") teardownListeners.push(fn);
    },
    deferReady: function () {
      deferred = true;
    },
    ready: function () {
      if (failed || readySent || tornDown) return;
      readySent = true;
      post("ready");
    },
    setDraft: function (value) {
      if (failed || tornDown) return;
      post("draft", { value: value });
    },
    fitContent: function (element) {
      if (failed || tornDown) return;
      sizeElement = element;
      if (initialized) observeHeight();
    },
    renewArtifacts: function () {
      if (failed || tornDown) return;
      post("renew_artifacts");
    },
    error: function (message) {
      failed = true;
      post("error", { message: String(message || "Widget error") });
    },
  });

  Object.defineProperty(window, "plynxWidget", {
    value: bridge,
    writable: false,
    configurable: false,
  });

  window.__plynxAutoReady = function () {
    if (!failed && !deferred && !readySent && !tornDown) {
      readySent = true;
      post("ready");
    }
  };
})();
`;

  return `<!doctype html>
<html lang="en" data-view="${bundle.view === "full" ? "full" : "mini"}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${frameCsp}">
<style id="plynx-widget-base-v${WIDGET_STYLE_VERSION}">${widgetBaseCss}</style>
<script id="plynx-widget-bootstrap">${escapeInlineTagClose(bootstrapScript, "script")}</script>
${styleBlock}
</head>
<body>
${bundle.html}
${packScriptBlock}
<script>window.__plynxAutoReady && window.__plynxAutoReady();</script>
</body>
</html>`;
}
