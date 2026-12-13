import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import {
  FeatherIcon,
  getPortIconColor,
  getPortIconName,
} from "./FeatherIcon";

describe("FeatherIcon component", () => {
  it("renders inline svg from feather-icons", () => {
    const { container } = render(<FeatherIcon name="play" size={18} />);
    const svg = container.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute("width")).toBe("18");
    expect(svg?.innerHTML).toContain("polygon");
  });

  it("falls back to circle icon for unknown icon names", () => {
    const { container } = render(<FeatherIcon name="non-existent-icon" />);
    const svg = container.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg?.innerHTML).toContain("circle");
  });

  it("maps port types and media types to feather icon names", () => {
    expect(getPortIconName("str")).toBe("type");
    expect(getPortIconName("str", "text/uri-list")).toBe("external-link");
    expect(getPortIconName("int")).toBe("hash");
    expect(getPortIconName("file", "image/png")).toBe("image");
    expect(getPortIconName("file", "audio/midi")).toBe("sliders");
    expect(getPortIconName("file", "audio/wav")).toBe("music");
    expect(getPortIconName("directory")).toBe("folder");
  });

  it.each([
    ["str", null, "str"], ["str", "text/uri-list", "url"],
    ["int", null, "number"], ["float", null, "number"], ["bool", null, "bool"],
    ["json", null, "json"], ["list", null, "json"], ["dict", null, "json"],
    ["file", null, "file"], ["directory", null, "dir"], ["unknown", null, "default"],
  ] as const)("uses the %s (%s) port palette", (type, media, token) => {
    expect(getPortIconColor(type, media)).toBe(`var(--port-${token})`);
  });
});
