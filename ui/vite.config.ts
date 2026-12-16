import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const { PLYNX_DEV_API_ORIGIN: apiOrigin = "http://127.0.0.1:8080" } =
    loadEnv(mode, ".", "PLYNX_DEV_API_ORIGIN");

  return {
    plugins: [react(), tailwindcss()],
    build: {
      outDir: "../packages/plynx/src/plynx/static",
      emptyOutDir: true,
    },
    server: {
      port: 3000,
      proxy: {
        "^/(api|runs)(/|$)": {
          target: apiOrigin,
          bypass(request) {
            const path = request.url?.split("?", 1)[0] ?? "";
            if (/^(?:\/api\/v1)?\/runs\/[^/]+\/nodes\/[^/]+\/outputs\/[^/]+\/view\/?$/.test(path)) {
              return "/index.html";
            }
          },
        },
        "/health": apiOrigin,
      },
    },
  };
});
