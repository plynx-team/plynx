export const WIDGET_STYLE_VERSION = 1;

type WidgetTokenName = `--plynx-widget-${string}`;

export interface WidgetStyling {
  version: typeof WIDGET_STYLE_VERSION;
  color_scheme: "light" | "dark";
  tokens: Record<WidgetTokenName, string>;
}

// The host palette and typography resolve here. Only public names cross the frame boundary.
const hostTokens = {
  "--plynx-widget-surface": "--bg-panel-secondary",
  "--plynx-widget-surface-raised": "--bg-card",
  "--plynx-widget-surface-inset": "--bg-inset",
  "--plynx-widget-surface-button": "--bg-button",
  "--plynx-widget-surface-button-hover": "--bg-button-hover",
  "--plynx-widget-text": "--text-primary",
  "--plynx-widget-text-muted": "--text-secondary",
  "--plynx-widget-text-disabled": "--text-tertiary",
  "--plynx-widget-text-on-accent": "--text-on-primary",
  "--plynx-widget-accent": "--color-primary",
  "--plynx-widget-accent-selected": "--color-primary-selected",
  "--plynx-widget-error": "--color-status-failed",
  "--plynx-widget-font-sans": "--font-sans",
  "--plynx-widget-font-mono": "--font-mono",
  "--plynx-widget-font-size-sm": "--font-size-sm",
  "--plynx-widget-font-size-base": "--font-size-base",
  "--plynx-widget-font-size-lg": "--font-size-lg",
  "--plynx-widget-font-weight-regular": "--font-weight-regular",
  "--plynx-widget-font-weight-semibold": "--font-weight-semibold",
  "--plynx-widget-border-color": "--border-default",
  "--plynx-widget-border-color-strong": "--border-strong",
  "--plynx-widget-border-radius": "--radius-control",
  "--plynx-widget-focus-color": "--color-primary-hover",
} satisfies Record<WidgetTokenName, string>;

// Shared dimensions from host field rows, controls and focus outlines.
const styleDimensions = {
  "--plynx-widget-line-height": "1.4",
  "--plynx-widget-space-1": "4px",
  "--plynx-widget-space-2": "6px",
  "--plynx-widget-space-3": "8px",
  "--plynx-widget-space-4": "12px",
  "--plynx-widget-space-5": "16px",
  "--plynx-widget-border-width": "1px",
  "--plynx-widget-focus-width": "2px",
  "--plynx-widget-focus-offset": "2px",
} satisfies Record<WidgetTokenName, string>;

export function readWidgetStyling(theme: "day" | "night"): WidgetStyling {
  const computed = getComputedStyle(document.documentElement);
  const tokens: WidgetStyling["tokens"] = { ...styleDimensions };
  for (const [name, hostName] of Object.entries(hostTokens)) {
    tokens[name as WidgetTokenName] = computed.getPropertyValue(hostName).trim();
  }
  return {
    version: WIDGET_STYLE_VERSION,
    color_scheme: theme === "day" ? "light" : "dark",
    tokens,
  };
}
