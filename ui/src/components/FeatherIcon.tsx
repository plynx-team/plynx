import type { SVGProps } from "react";
import feather from "feather-icons";

const DEFAULT_PROPS = {
  xmlns: "http://www.w3.org/2000/svg",
  width: 16,
  height: 16,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

export type FeatherIconName = keyof typeof feather.icons | (string & {});

export interface FeatherIconProps extends SVGProps<SVGSVGElement> {
  name: FeatherIconName;
  size?: number;
}

export function FeatherIcon({
  name,
  size = 16,
  className = "",
  ...props
}: FeatherIconProps) {
  const iconsDict = feather.icons as Record<
    string,
    { contents: string } | undefined
  >;
  const iconData = iconsDict[name] ?? iconsDict["circle"];

  return (
    <svg
      {...DEFAULT_PROPS}
      width={size}
      height={size}
      className={`inline-block shrink-0 ${className}`.trim()}
      aria-hidden="true"
      {...props}
      dangerouslySetInnerHTML={{ __html: iconData ? iconData.contents : "" }}
    />
  );
}

export function getPortIconName(
  portType: string,
  media?: string | null,
): FeatherIconName {
  if (media === "text/uri-list") return "external-link";
  if (media) {
    if (media.startsWith("image/")) return "image";
    if (media === "audio/midi" || media === "audio/x-midi") return "sliders";
    if (media.startsWith("audio/")) return "music";
    if (media === "application/pdf") return "file-text";
    if (media === "text/csv") return "table";
    if (media === "text/markdown") return "book-open";
  }
  switch (portType) {
    case "str":
      return "type";
    case "int":
    case "float":
      return "hash";
    case "bool":
      return "toggle-left";
    case "json":
    case "dict":
    case "list":
      return "code";
    case "file":
      return "file";
    case "directory":
      return "folder";
    default:
      return "circle";
  }
}

export function getPortIconColor(portType: string, media?: string | null): string {
  if (media === "text/uri-list") return "var(--port-url)";
  switch (portType) {
    case "str":
      return "var(--port-str)";
    case "int":
    case "float":
      return "var(--port-number)";
    case "bool":
      return "var(--port-bool)";
    case "json":
    case "dict":
    case "list":
      return "var(--port-json)";
    case "file":
      return "var(--port-file)";
    case "directory":
      return "var(--port-dir)";
    default:
      return "var(--port-default)";
  }
}
