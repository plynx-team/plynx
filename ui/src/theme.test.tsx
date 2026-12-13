/// <reference types="vite/client" />
import html from "../index.html?raw";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Navbar } from "./components/Navbar";
import { ThemeProvider } from "./theme";

const key = "plynx:ui:theme";
const bootScript = new DOMParser().parseFromString(html, "text/html")
  .head.querySelector("script:not([src])")!.textContent!;

function mockSystemTheme(dark: boolean) {
  const media = Object.assign(new EventTarget(), { matches: dark });
  vi.stubGlobal("matchMedia", (query: string) => {
    expect(query).toBe("(prefers-color-scheme: dark)");
    return media;
  });
  return (matches: boolean) => act(() => {
    media.matches = matches;
    media.dispatchEvent(new Event("change"));
  });
}

function mountNavbar() {
  return render(<ThemeProvider><Navbar /></ThemeProvider>);
}

function expectTheme(theme: string) {
  expect(document.documentElement.dataset.theme).toBe(theme);
  expect(document.documentElement.style.colorScheme).toBe(theme === "day" ? "light" : "dark");
}

const toggleButton = () =>
  screen.getByRole("button", { name: /^Switch to (Day|Night) theme$/ });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.style.colorScheme = "";
});

it.each([
  [null, false, "day", "Switch to Night theme"],
  ["invalid", true, "night", "Switch to Day theme"],
  ["system", true, "night", "Switch to Day theme"],
  ["day", true, "day", "Switch to Night theme"],
  ["night", false, "night", "Switch to Day theme"],
] as const)("resolves %s with dark=%s before and after mount", (stored, dark, theme, label) => {
  mockSystemTheme(dark);
  if (stored) window.localStorage.setItem(key, stored);
  window.eval(bootScript);
  expectTheme(theme);
  mountNavbar();
  expectTheme(theme);
  expect(toggleButton().getAttribute("aria-label")).toBe(label);
});

it("follows live OS changes until toggled, then persists the chosen theme", () => {
  const setDark = mockSystemTheme(false);
  const view = mountNavbar();
  expectTheme("day");
  setDark(true);
  expectTheme("night");

  fireEvent.click(toggleButton());
  expect(window.localStorage.getItem(key)).toBe("day");
  expectTheme("day");
  setDark(false);
  setDark(true);
  expectTheme("day");

  fireEvent.click(toggleButton());
  setDark(false);
  expectTheme("night");
  expect(window.localStorage.getItem(key)).toBe("night");
  view.unmount();
  mountNavbar();
  expect(toggleButton().getAttribute("aria-label")).toBe("Switch to Day theme");
  expectTheme("night");
});

it("supports OS detection and session toggles when storage is blocked", () => {
  mockSystemTheme(true);
  const blocked = () => { throw new DOMException("Storage blocked", "SecurityError"); };
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
  window.eval(bootScript);
  expectTheme("night");
  mountNavbar();
  fireEvent.click(toggleButton());
  expectTheme("day");
});
