import {
  createContext, useContext, useLayoutEffect, useState, useSyncExternalStore,
  type ReactNode,
} from "react";

type ResolvedTheme = "day" | "night";

interface ThemeState {
  resolvedTheme: ResolvedTheme;
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeState | null>(null);
const storageKey = "plynx:ui:theme";
const darkQuery = "(prefers-color-scheme: dark)";

function readStoredTheme(): ResolvedTheme | null {
  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored === "day" || stored === "night") return stored;
  } catch {
    // OS theme detection still works when storage is unavailable.
  }
  return null;
}

function watchSystemTheme(update: () => void) {
  const media = window.matchMedia?.(darkQuery);
  media?.addEventListener("change", update);
  return () => media?.removeEventListener("change", update);
}

function systemTheme(): ResolvedTheme {
  return window.matchMedia?.(darkQuery).matches ? "night" : "day";
}

function skipSubscription() {
  return () => {};
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [override, setOverride] = useState<ResolvedTheme | null>(readStoredTheme);
  const resolvedTheme = useSyncExternalStore(
    override === null ? watchSystemTheme : skipSubscription,
    override === null ? systemTheme : () => override,
  );

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.style.colorScheme = resolvedTheme === "night" ? "dark" : "light";
  }, [resolvedTheme]);

  function toggleTheme() {
    const next: ResolvedTheme = resolvedTheme === "night" ? "day" : "night";
    setOverride(next);
    try {
      window.localStorage.setItem(storageKey, next);
    } catch {
      // Keep the selection for this session.
    }
  }

  return (
    <ThemeContext.Provider value={{ resolvedTheme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const theme = useContext(ThemeContext);
  if (!theme) throw new Error("useTheme requires a ThemeProvider");
  return theme;
}

export function useResolvedTheme(): ResolvedTheme {
  const theme = useContext(ThemeContext);
  if (theme) return theme.resolvedTheme;
  if (typeof document !== "undefined") {
    return document.documentElement.dataset.theme === "day" ? "day" : "night";
  }
  return "night";
}
