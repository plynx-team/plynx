import type { ReactElement } from "react";
import { render } from "@testing-library/react";
import { ThemeProvider } from "../theme";

export function renderWithTheme(ui: ReactElement) {
  return render(ui, { wrapper: ThemeProvider });
}
