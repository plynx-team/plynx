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
        // The report frame policy needs the host and port the browser sees.
        "^/(api|runs)(/|$)": { target: apiOrigin, changeOrigin: false },
        "/health": apiOrigin,
      },
    },
  };
});
