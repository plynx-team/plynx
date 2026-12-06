import { execFileSync } from "node:child_process";
import { defineConfig, devices } from "@playwright/test";

function resolveE2ePort(): number {
  const fromEnv = Number(process.env.PLYNX_E2E_PORT);
  if (Number.isInteger(fromEnv) && fromEnv > 0) return fromEnv;

  const allowReuse = !process.env.CI;
  const probeScript = `
    const http = require("node:http");
    const net = require("node:net");
    const allowReuse = ${JSON.stringify(allowReuse)};
    const candidates = [8088, 18088, 18098];

    function checkPlynxHealth(port) {
      return new Promise((resolve) => {
        const req = http.get({ host: "127.0.0.1", port, path: "/health", timeout: 800 }, (res) => {
          let body = "";
          res.on("data", (c) => { body += c; });
          res.on("end", () => {
            try {
              resolve(res.statusCode === 200 && JSON.parse(body)?.status === "ok");
            } catch {
              resolve(false);
            }
          });
        });
        req.on("error", () => resolve(false));
        req.on("timeout", () => { req.destroy(); resolve(false); });
      });
    }

    function canBind(port) {
      return new Promise((resolve) => {
        const srv = net.createServer();
        srv.once("error", () => resolve(false));
        srv.listen(port, "127.0.0.1", () => srv.close(() => resolve(true)));
      });
    }

    (async () => {
      for (const port of candidates) {
        if (await canBind(port)) { console.log(port); return; }
        if (allowReuse && await checkPlynxHealth(port)) { console.log(port); return; }
      }
      console.log(8088);
    })();
  `;
  const selected =
    Number(execFileSync(process.execPath, ["-e", probeScript], { encoding: "utf8" }).trim()) ||
    8088;
  process.env.PLYNX_E2E_PORT = String(selected);
  return selected;
}

const e2ePort = resolveE2ePort();
const baseURL = `http://127.0.0.1:${e2ePort}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  workers: 1,
  timeout: 30000,
  use: {
    baseURL,
    trace: "on-first-retry",
  },
  webServer: {
    command: `cd .. && ${process.env.UV_BIN || "uv"} run plynx ui --no-browser --port ${e2ePort}`,
    url: `${baseURL}/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 30000,
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
