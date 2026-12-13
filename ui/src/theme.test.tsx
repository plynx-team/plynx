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

const button = (name: string) => screen.getByRole("button", { name });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.style.colorScheme = "";
});

it.each([
  [null, false, "System", "day"],
  ["invalid", true, "System", "night"],
  ["system", true, "System", "night"],
  ["day", true, "Day", "day"],
  ["night", false, "Night", "night"],
] as const)("resolves %s with dark=%s before and after mount", (stored, dark, label, theme) => {
  mockSystemTheme(dark);
  if (stored) window.localStorage.setItem(key, stored);
  window.eval(bootScript);
  expectTheme(theme);
  mountNavbar();
  expectTheme(theme);
  expect(button(label).getAttribute("aria-pressed")).toBe("true");
});

it("follows live system changes until an explicit choice and resumes on System", () => {
  const setDark = mockSystemTheme(false);
  const view = mountNavbar();
  setDark(true);
  expectTheme("night");

  fireEvent.click(button("Day"));
  expect(window.localStorage.getItem(key)).toBe("day");
  expectTheme("day");
  setDark(false);
  setDark(true);
  expectTheme("day");

  fireEvent.click(button("Night"));
  setDark(false);
  expectTheme("night");
  expect(window.localStorage.getItem(key)).toBe("night");
  view.unmount();
  mountNavbar();
  expect(button("Night").getAttribute("aria-pressed")).toBe("true");
  expectTheme("night");

  fireEvent.click(button("System"));
  expect(window.localStorage.getItem(key)).toBe("system");
  expectTheme("day");
  setDark(true);
  expectTheme("night");
});

it("supports system detection and session overrides when storage is blocked", () => {
  mockSystemTheme(true);
  const blocked = () => { throw new DOMException("Storage blocked", "SecurityError"); };
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
  window.eval(bootScript);
  expectTheme("night");
  mountNavbar();
  fireEvent.click(button("Day"));
  expectTheme("day");
});
