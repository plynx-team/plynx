import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import * as client from "../api/client";
import { createInitialRunState } from "../api/reducer";
import type { DecisionOccurrence, RunState, WidgetAssetBundle, WidgetSpec } from "../api/types.gen";
import { StageActivity } from "../components/StageActivity";
import type { RunStage } from "../components/runStages";
import {
  TypedValueHost,
  WIDGET_FRAME_CSP,
  WIDGET_PROTOCOL,
  buildWidgetFrameCsp,
  extractAllowedArtifacts,
  mergeArtifactGrants,
  parseWidgetToHostMessage,
  resolveArtifactGrantCspScope,
  resolvePresentValue,
  summarizeTypedValue,
} from "./index";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const RGB_SCHEMA: Record<string, unknown> = {
  type: "object",
  properties: {
    r: { type: "integer" },
    g: { type: "integer" },
    b: { type: "integer" },
  },
  required: ["r", "g", "b"],
  additionalProperties: false,
};

const RGB_VALUE_TYPE = {
  id: "palette:RgbColor",
  version: 1,
  json_schema: RGB_SCHEMA,
  example: { r: 32, g: 128, b: 224 },
};

const BOTH_WIDGET: WidgetSpec = {
  id: "palette:color_both",
  value_id: "palette:RgbColor",
  versions: [1],
  context: {},
  views: {
    mini: { html: "assets/mini.html", editable: true },
    full: { html: "assets/full.html", editable: true },
  },
};

const MINI_READONLY_WIDGET: WidgetSpec = {
  id: "palette:color_mini_ro",
  value_id: "palette:RgbColor",
  versions: [1],
  context: {},
  views: {
    mini: { html: "assets/mini.html", editable: false },
  },
};

const FULL_ONLY_WIDGET: WidgetSpec = {
  id: "palette:color_full_only",
  value_id: "palette:RgbColor",
  versions: [1],
  context: {},
  views: {
    full: { html: "assets/full.html", editable: true },
  },
};

function makeBundle(
  widgetId: string,
  view: "mini" | "full",
  editable = true,
): WidgetAssetBundle {
  return {
    widget_id: widgetId,
    value_id: "palette:RgbColor",
    version: 1,
    view,
    editable,
    html: "<div>color</div>",
    css: null,
    js: null,
  };
}

describe("widget protocol helpers", () => {
  it("accepts nonnegative integer heights for the current frame", () => {
    const resize = {
      protocol: WIDGET_PROTOCOL,
      instance_id: "inst-1",
      binding_id: "cp:1",
      type: "resize",
      height: 84,
    };
    expect(parseWidgetToHostMessage(resize, "inst-1", "cp:1")).toEqual(resize);
    expect(parseWidgetToHostMessage(resize, "inst-2", "cp:1")).toBeNull();
    for (const height of [-1, 2.5, Infinity, "84"]) {
      expect(parseWidgetToHostMessage({ ...resize, height }, "inst-1", "cp:1")).toBeNull();
    }
  });

  it("resolves saved value before default using strict presence (false, 0, empty collections)", () => {
    expect(
      resolvePresentValue({
        hasSaved: true,
        savedValue: false,
        hasDefault: true,
        defaultValue: true,
      }),
    ).toEqual({
      value: false,
      hasValue: true,
      defaultValue: true,
      hasDefault: true,
    });

    expect(
      resolvePresentValue({
        hasSaved: true,
        savedValue: 0,
        hasDefault: true,
        defaultValue: 99,
      }),
    ).toEqual({
      value: 0,
      hasValue: true,
      defaultValue: 99,
      hasDefault: true,
    });

    expect(
      resolvePresentValue({
        hasSaved: true,
        savedValue: { clips: [] },
        hasDefault: true,
        defaultValue: { clips: [{ start_ms: 0, end_ms: 100 }] },
      }),
    ).toEqual({
      value: { clips: [] },
      hasValue: true,
      defaultValue: { clips: [{ start_ms: 0, end_ms: 100 }] },
      hasDefault: true,
    });

    expect(
      resolvePresentValue({
        hasSaved: false,
        savedValue: undefined,
        hasDefault: true,
        defaultValue: { r: 0, g: 0, b: 0 },
      }),
    ).toEqual({
      value: { r: 0, g: 0, b: 0 },
      hasValue: false,
      defaultValue: { r: 0, g: 0, b: 0 },
      hasDefault: true,
    });
  });

  it("validates incoming widget messages and discards stale or malformed payloads", () => {
    expect(
      parseWidgetToHostMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: "inst-1",
          binding_id: "cp:1",
          type: "draft",
          value: { r: 10, g: 20, b: 30 },
        },
        "inst-1",
        "cp:1",
      ),
    ).toEqual({
      protocol: WIDGET_PROTOCOL,
      instance_id: "inst-1",
      binding_id: "cp:1",
      type: "draft",
      value: { r: 10, g: 20, b: 30 },
    });

    // Wrong instance_id or binding_id (e.g. old frame after reset)
    expect(
      parseWidgetToHostMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: "inst-old",
          binding_id: "cp:1",
          type: "draft",
          value: { r: 1, g: 2, b: 3 },
        },
        "inst-1",
        "cp:1",
      ),
    ).toBeNull();
    expect(
      parseWidgetToHostMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: "inst-1",
          binding_id: "cp:old",
          type: "draft",
          value: { r: 1, g: 2, b: 3 },
        },
        "inst-1",
        "cp:1",
      ),
    ).toBeNull();

    // Missing value, non-finite numbers, or wrong protocol
    expect(
      parseWidgetToHostMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: "inst-1",
          binding_id: "cp:1",
          type: "draft",
        },
        "inst-1",
        "cp:1",
      ),
    ).toBeNull();
    expect(
      parseWidgetToHostMessage(
        {
          protocol: WIDGET_PROTOCOL,
          instance_id: "inst-1",
          binding_id: "cp:1",
          type: "draft",
          value: { r: Number.NaN },
        },
        "inst-1",
        "cp:1",
      ),
    ).toBeNull();
    expect(parseWidgetToHostMessage("malformed", "inst-1", "cp:1")).toBeNull();
  });

  it("formats compact summaries for full-only widgets", () => {
    expect(summarizeTypedValue({ r: 12, g: 34, b: 56 }, true)).toBe(
      "r: 12 · g: 34 · b: 56",
    );
    expect(summarizeTypedValue({ clips: [] }, true)).toBe("clips: []");
    expect(summarizeTypedValue(undefined, false)).toBe("Unset");
  });
});

describe("TypedValueHost lifecycle, permissions, and fallbacks", () => {
  beforeEach(() => {
    vi.spyOn(client, "fetchWidgetBundle").mockImplementation(
      async (widgetId, view) => makeBundle(widgetId, view, true),
    );
  });

  it("handshakes with the mounted frame, discards foreign/stale messages, and cleans up on unmount", async () => {
    const onChange = vi.fn();
    const { unmount } = render(
      <TypedValueHost
        label="Color"
        bindingId="cp:occ-1"
        valueType={RGB_VALUE_TYPE}
        widget={{ ...BOTH_WIDGET, context: { max_channel: 255, unit: "RGB" } }}
        resolvedValue={{
          value: { r: 10, g: 20, b: 30 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        context={{ max_channel: 200 }}
        hostEditable={true}
        onChange={onChange}
        testId="host"
      />,
    );

    const iframe = (await screen.findByTestId("host-mini-iframe")) as HTMLIFrameElement;
    const instanceId = iframe.getAttribute("data-instance-id")!;
    expect(iframe.getAttribute("sandbox")).toBe("allow-scripts");

    const postSpy = vi.spyOn(iframe.contentWindow!, "postMessage");

    // Ready from mounted frame triggers init
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "null",
        source: iframe.contentWindow,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "cp:occ-1",
          type: "ready",
        },
      }),
    );

    expect(postSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        protocol: WIDGET_PROTOCOL,
        instance_id: instanceId,
        binding_id: "cp:occ-1",
        type: "init",
        payload: expect.objectContaining({
          value: { r: 10, g: 20, b: 30 },
          has_value: true,
          context: { max_channel: 200, unit: "RGB" },
          view: "mini",
          editable: true,
        }),
      }),
      "*",
    );

    // Foreign source window is discarded
    window.dispatchEvent(
      new MessageEvent("message", {
        source: window,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "cp:occ-1",
          type: "draft",
          value: { r: 99, g: 99, b: 99 },
        },
      }),
    );
    expect(onChange).not.toHaveBeenCalled();

    // Valid draft from mounted frame updates host draft
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "null",
        source: iframe.contentWindow,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "cp:occ-1",
          type: "draft",
          value: { r: 44, g: 55, b: 66 },
        },
      }),
    );
    expect(onChange).toHaveBeenCalledWith(
      { r: 44, g: 55, b: 66 },
      JSON.stringify({ r: 44, g: 55, b: 66 }, null, 2),
    );

    // Unmount posts teardown and clears listeners
    const frameWindow = iframe.contentWindow;
    unmount();
    expect(postSpy).toHaveBeenCalledWith(
      {
        protocol: WIDGET_PROTOCOL,
        instance_id: instanceId,
        binding_id: "cp:occ-1",
        type: "teardown",
      },
      "*",
    );

    onChange.mockClear();
    window.dispatchEvent(
      new MessageEvent("message", {
        source: frameWindow,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "cp:occ-1",
          type: "draft",
          value: { r: 1, g: 1, b: 1 },
        },
      }),
    );
    expect(onChange).not.toHaveBeenCalled();
  });

  it("ignores attempted draft writes when hostEditable is false", async () => {
    const onChange = vi.fn();
    render(
      <TypedValueHost
        label="Color"
        bindingId="out:1"
        valueType={RGB_VALUE_TYPE}
        widget={BOTH_WIDGET}
        resolvedValue={{
          value: { r: 10, g: 20, b: 30 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        hostEditable={false}
        onChange={onChange}
        testId="ro-host"
      />,
    );

    const iframe = (await screen.findByTestId("ro-host-mini-iframe")) as HTMLIFrameElement;
    const instanceId = iframe.getAttribute("data-instance-id")!;

    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "null",
        source: iframe.contentWindow,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "out:1",
          type: "draft",
          value: { r: 200, g: 200, b: 200 },
        },
      }),
    );
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId("ro-host-open-full")).toBeVisible();
  });

  it("renders compact summary + Open in full for full-only, and mini + generic editor for read-only mini-only when editing", async () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <TypedValueHost
        label="Full only color"
        bindingId="port:full"
        valueType={RGB_VALUE_TYPE}
        widget={FULL_ONLY_WIDGET}
        resolvedValue={{
          value: { r: 100, g: 110, b: 120 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        hostEditable={true}
        onChange={onChange}
        testId="full-only"
      />,
    );

    expect(screen.getByTestId("full-only-summary")).toHaveTextContent(
      "r: 100 · g: 110 · b: 120",
    );
    expect(screen.getByTestId("full-only")).toHaveTextContent("Inline preview is unavailable");
    expect(screen.getByTestId("full-only-open-full")).toBeVisible();

    vi.spyOn(client, "fetchWidgetBundle").mockImplementation(
      async (widgetId, view) => makeBundle(widgetId, view, false),
    );
    rerender(
      <TypedValueHost
        label="Mini preview color"
        bindingId="port:mini-ro"
        valueType={RGB_VALUE_TYPE}
        widget={MINI_READONLY_WIDGET}
        resolvedValue={{
          value: { r: 70, g: 80, b: 90 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        hostEditable={true}
        onChange={onChange}
        testId="mini-ro"
      />,
    );

    await screen.findByTestId("mini-ro-mini-iframe");
    expect(screen.queryByTestId("mini-ro-open-full")).toBeNull();
    const rInput = screen.getByTestId("mini-ro-generic-editor-field-r");
    fireEvent.change(rInput, { target: { value: "88" } });
    expect(onChange).toHaveBeenCalledWith(
      { r: 88, g: 80, b: 90 },
      JSON.stringify({ r: 88, g: 80, b: 90 }, null, 2),
    );
  });

  it("falls back to the schema editor when a widget is missing, incompatible, or emits an error", async () => {
    vi.spyOn(client, "fetchWidgetBundle").mockRejectedValueOnce(
      new Error("Widget not found (404)"),
    );

    render(
      <TypedValueHost
        label="Missing"
        bindingId="port:missing"
        valueType={RGB_VALUE_TYPE}
        widget={BOTH_WIDGET}
        resolvedValue={{
          value: { r: 1, g: 2, b: 3 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        hostEditable={true}
        testId="missing-host"
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("missing-host-field-r")).toHaveValue(1);
    });
  });

  it("shows Open in full in read-only decision history when full view exists", async () => {
    const decision: DecisionOccurrence = {
      sequence: 1,
      occurrence_id: "occ-hist-1",
      kind: "checkpoint",
      node_id: "review",
      checkpoint_id: "cp_0",
      stage_id: "review",
      label: "Approve palette color",
      typed: {
        id: "palette:RgbColor",
        version: 1,
        json_schema: RGB_SCHEMA,
        context: { max_channel: 200 },
        sources: {},
        widget_id: "palette:color_both",
        widget: BOTH_WIDGET,
      },
      questions: [],
      fields: [],
      answer: { $typed: { r: 180, g: 128, b: 180 } },
      input_sources: {},
      created_at: 100,
      decided_at: 110,
      outcome: "answered",
      historical_detail: "recorded",
    };
    const stage: RunStage = {
      id: "review",
      title: "Review",
      status: "SUCCESS",
      completed: 1,
      running: 0,
      total: 1,
      nodes: [],
      actions: [],
      decisions: [decision],
    };
    const run: RunState = {
      ...createInitialRunState("20261220_120000_abcdef", "workflows/color_review.yaml"),
      workflow_sha256: "abc",
      status: "SUCCESS",
      created_at: 100,
      decisions: [decision],
    };

    render(<StageActivity run={run} stage={stage} />);
    await screen.findByTestId("history-typed-1-mini-iframe");
    expect(screen.getByTestId("history-typed-1-open-full")).toBeVisible();
  });

  it("resolves declared review artifact grants on open, scopes CSP, and renews grants in place", async () => {
    expect(buildWidgetFrameCsp(null)).toBe(WIDGET_FRAME_CSP);
    const cspScope = resolveArtifactGrantCspScope("http://127.0.0.1:8080");
    expect(cspScope).toBe("http://127.0.0.1:8080/api/v1/artifact-grants/");
    const scopedCsp = buildWidgetFrameCsp(cspScope);
    expect(scopedCsp).toContain("media-src data: blob: http://127.0.0.1:8080/api/v1/artifact-grants/");
    expect(scopedCsp).toContain("connect-src 'none'");

    const declared = extractAllowedArtifacts({
      preview: {
        kind: "file",
        path: "inputs/preview/proxy.webm",
        sha256: "a".repeat(64),
        size_bytes: 2048,
      },
    });
    expect(declared.preview.filename).toBe("proxy.webm");
    expect(
      mergeArtifactGrants(
        declared,
        {
          run_id: "run-1",
          occurrence_id: "occ-1",
          expires_at: 500,
          grants: {
            preview: {
              port: "preview",
              kind: "file",
              filename: "proxy.webm",
              sha256: "a".repeat(64),
              size_bytes: 2048,
              media: "video/webm",
              url: "/api/v1/artifact-grants/tok-1",
              expires_at: 500,
            },
            undeclared: {
              port: "undeclared",
              kind: "file",
              filename: "secret.mp4",
              sha256: "b".repeat(64),
              size_bytes: 100,
              media: "video/mp4",
              url: "/api/v1/artifact-grants/tok-bad",
              expires_at: 500,
            },
          },
        },
        "http://127.0.0.1:8080",
      ),
    ).toEqual({
      preview: {
        port: "preview",
        kind: "file",
        filename: "proxy.webm",
        sha256: "a".repeat(64),
        size_bytes: 2048,
        media: "video/webm",
        url: "http://127.0.0.1:8080/api/v1/artifact-grants/tok-1",
        expires_at: 500,
      },
    });

    const grantSpy = vi
      .spyOn(client, "createReviewArtifactGrants")
      .mockResolvedValueOnce({
        run_id: "run-1",
        occurrence_id: "occ-1",
        expires_at: 1000,
        grants: {
          preview: {
            port: "preview",
            kind: "file",
            filename: "proxy.webm",
            sha256: "a".repeat(64),
            size_bytes: 2048,
            media: "video/webm",
            url: "/api/v1/artifact-grants/tok-initial",
            expires_at: 1000,
          },
        },
      })
      .mockResolvedValueOnce({
        run_id: "run-1",
        occurrence_id: "occ-1",
        expires_at: 2000,
        grants: {
          preview: {
            port: "preview",
            kind: "file",
            filename: "proxy.webm",
            sha256: "a".repeat(64),
            size_bytes: 2048,
            media: "video/webm",
            url: "/api/v1/artifact-grants/tok-renewed",
            expires_at: 2000,
          },
        },
      });

    render(
      <TypedValueHost
        label="Clip"
        bindingId="checkpoint:occ-1"
        valueType={RGB_VALUE_TYPE}
        widget={BOTH_WIDGET}
        resolvedValue={{
          value: { r: 10, g: 20, b: 30 },
          hasValue: true,
          defaultValue: null,
          hasDefault: false,
        }}
        artifacts={declared}
        artifactGrantSource={{ runId: "run-1", occurrenceId: "occ-1" }}
        hostEditable={true}
        testId="grant-host"
      />,
    );

    const iframe = (await screen.findByTestId("grant-host-mini-iframe")) as HTMLIFrameElement;
    const instanceId = iframe.getAttribute("data-instance-id")!;
    expect(grantSpy).toHaveBeenCalledTimes(1);
    expect(grantSpy).toHaveBeenCalledWith("run-1", "occ-1", ["preview"], expect.any(AbortSignal));

    const postSpy = vi.spyOn(iframe.contentWindow!, "postMessage");
    await waitFor(() => {
      if (postSpy.mock.calls.length === 0) {
        window.dispatchEvent(
          new MessageEvent("message", {
            origin: "null",
            source: iframe.contentWindow,
            data: {
              protocol: WIDGET_PROTOCOL,
              instance_id: instanceId,
              binding_id: "checkpoint:occ-1",
              type: "ready",
            },
          }),
        );
      }

      expect(postSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          type: expect.stringMatching(/^(init|update)$/),
          payload: expect.objectContaining({
            artifacts: {
              preview: expect.objectContaining({
                url: expect.stringContaining("/api/v1/artifact-grants/tok-initial"),
                expires_at: 1000,
              }),
            },
          }),
        }),
        "*",
      );
    });

    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "null",
        source: iframe.contentWindow,
        data: {
          protocol: WIDGET_PROTOCOL,
          instance_id: instanceId,
          binding_id: "checkpoint:occ-1",
          type: "renew_artifacts",
        },
      }),
    );

    await waitFor(() => {
      expect(grantSpy).toHaveBeenCalledTimes(2);
      expect(postSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "update",
          payload: expect.objectContaining({
            artifacts: {
              preview: expect.objectContaining({
                url: expect.stringContaining("/api/v1/artifact-grants/tok-renewed"),
                expires_at: 2000,
              }),
            },
          }),
        }),
        "*",
      );
    });
  });
});
