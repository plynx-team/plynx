import {
  createContext, useContext, useLayoutEffect, useState, useSyncExternalStore,
  type ReactNode,
} from "react";

type ResolvedTheme = "day" | "night";
type ThemePreference = "system" | ResolvedTheme;

interface ThemeState {
  preference: ThemePreference;
  resolvedTheme: ResolvedTheme;
  setPreference: (value: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeState | null>(null);
const storageKey = "plynx:ui:theme";
const darkQuery = "(prefers-color-scheme: dark)";

function readPreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored === "day" || stored === "night") return stored;
  } catch {
    // System mode also works when storage is unavailable.
  }
  return "system";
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
  const [preference, updatePreference] = useState(readPreference);
  const resolvedTheme = useSyncExternalStore(
    preference === "system" ? watchSystemTheme : skipSubscription,
    preference === "system" ? systemTheme : () => preference,
  );

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.style.colorScheme = resolvedTheme === "night" ? "dark" : "light";
  }, [resolvedTheme]);

  function setPreference(value: ThemePreference) {
    updatePreference(value);
    try {
      window.localStorage.setItem(storageKey, value);
    } catch {
      // Keep the selection for this session.
    }
  }

  return (
    <ThemeContext.Provider value={{ preference, resolvedTheme, setPreference }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const theme = useContext(ThemeContext);
  if (!theme) throw new Error("useTheme requires a ThemeProvider");
  return theme;
}
