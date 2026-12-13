import { expect, test, type Page } from "@playwright/test";

function themeToggle(page: Page) {
  return page.locator(".Header").getByRole("button", { name: /^Switch to (Day|Night) theme$/ });
}

async function selectTheme(page: Page, theme: "Day" | "Night") {
  const target = theme.toLowerCase();
  if ((await page.locator("html").getAttribute("data-theme")) !== target) {
    await themeToggle(page).click();
  }
  await expect(page.locator("html")).toHaveAttribute("data-theme", target);
}

test("header theme follows OS until toggled and persists overrides", async ({ page }) => {
  const root = page.locator("html");
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect(root).toHaveAttribute("data-theme", "day");
  await expect(themeToggle(page)).toHaveAttribute("aria-label", "Switch to Night theme");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(root).toHaveAttribute("data-theme", "night");
  await expect(themeToggle(page)).toHaveAttribute("aria-label", "Switch to Day theme");

  for (const [name, nextLabel, scheme, opposite] of [
    ["Day", "Switch to Night theme", "light", "dark"],
    ["Night", "Switch to Day theme", "dark", "light"],
  ] as const) {
    await themeToggle(page).click();
    await page.emulateMedia({ colorScheme: scheme });
    await page.emulateMedia({ colorScheme: opposite });
    await expect(root).toHaveAttribute("data-theme", name.toLowerCase());
    await page.reload();
    await expect(themeToggle(page)).toHaveAttribute("aria-label", nextLabel);
    await expect(root).toHaveAttribute("data-theme", name.toLowerCase());
    await expect(root).toHaveCSS("color-scheme", scheme);
  }
});

test("inspect the same failed image run in Day and Night", async ({ page, request }, info) => {
  test.setTimeout(60000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const response = await request.post("/api/v1/runs", { data: {
    workflow_path: "theme-fractal-study.yaml",
    no_cache: true,
    workflow: {
      name: "Fractal study",
      description: "Render a Mandelbrot image and inspect the result.",
      stages: {
        render: { title: "Render image", outputs: [{ ref: "$fractal.image", label: "Fractal" }] },
        inspect: { title: "Inspect file" },
      },
      nodes: {
        fractal: { stage: "render", op: "media_studio/image:MandelbrotFractal", inputs: { width: 320, height: 240 } },
        read: { stage: "inspect", op: "standard_io/demo:ReadText", inputs: { path: "$fractal.image" } },
      },
    },
  } });
  await expect(response).toBeOK();
  const { run_id } = await response.json();
  await page.goto(`/#/runs/${run_id}`);
  await expect(page.getByTestId("run-status-badge")).toHaveText("FAILED", { timeout: 30000 });

  const capture = async (scene: string, check: (scheme: "light" | "dark") => Promise<void>) => {
    for (const [theme, scheme] of [["Day", "light"], ["Night", "dark"]] as const) {
      await selectTheme(page, theme);
      const logo = page.locator(".Header").getByRole("img", { name: "PLynx" });
      await expect(logo).toBeVisible();
      await expect(logo).toHaveJSProperty("naturalWidth", 538);
      await check(scheme);
      await page.screenshot({ path: info.outputPath(`${theme}-${scene}.png`), animations: "disabled" });
    }
  };

  await page.getByTestId("view-toggle-graph").click();
  const graph = page.locator(".react-flow");
  const edge = graph.locator(".react-flow__edge");
  // A horizontal SVG path can have a zero-height bounding box.
  const path = edge.locator("path.react-flow__edge-path");
  await expect(path).toHaveCount(1);
  const point = await path.evaluate(element => {
    const line = element as SVGPathElement;
    const middle = line.getPointAtLength(line.getTotalLength() / 2).matrixTransform(line.getScreenCTM()!);
    return { x: middle.x, y: middle.y };
  });
  await page.mouse.click(point.x, point.y);
  await capture("graph", async scheme => {
    await expect(graph).toHaveClass(new RegExp(`\\b${scheme}\\b`));
    await expect(graph.locator(".react-flow__background pattern path.cross")).toHaveAttribute("d", /V.+H/);
    await expect(edge).toHaveClass(/is-selected-edge/);
    await expect(page.getByTestId("graph-node-status-read")).toHaveText("FAILED");
    await expect(page.locator(".BackgroundLabels")).toContainText("Fractal study");
  });

  await page.getByTestId("view-toggle-stepper").click();
  const render = page.getByTestId("stage-card-render");
  await render.locator("summary").first().click();
  const thumbnail = render.getByRole("img", { name: "Fractal" });
  await capture("stepper", async () => {
    await expect(thumbnail).toHaveJSProperty("naturalWidth", 320);
    await expect(page.getByTestId("stage-card-inspect").getByText("FAILED", { exact: true }).first()).toBeVisible();
  });

  // Switch before opening the modal, which owns focus until dismissed.
  for (const theme of ["Day", "Night"] as const) {
    await selectTheme(page, theme);
    await render.getByRole("button", { name: "Preview Fractal" }).click();
    const preview = page.getByRole("dialog").getByRole("img");
    await expect(preview).toHaveJSProperty("naturalWidth", 320);
    await page.screenshot({ path: info.outputPath(`${theme}-preview.png`), animations: "disabled" });
    await page.keyboard.press("Escape");
  }

  await page.getByRole("button", { name: "View failure logs" }).click();
  await capture("logs", async () => {
    await expect(page.getByRole("tab", { name: "stderr" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("logs-panel")).toContainText("UnicodeDecodeError");
  });
});
