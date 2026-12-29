import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Dev server only: proxy API paths to the backend so the app can use same-origin paths
// (src/api.ts). Point it at a gateway on another port with VITE_API_PROXY, e.g.
// `VITE_API_PROXY=http://127.0.0.1:8010 pnpm dev`. The production bundle (`pnpm build`)
// has no proxy: `sova gateway` serves it from the API's own origin, or it is uploaded to
// S3 with VITE_API_BASE baked in (docs/design/deployment-shapes.md).
const apiProxy = process.env.VITE_API_PROXY ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // The first page's own code is about 580 kB (190 kB sent); every screen is its own chunk already.
  // Warn when it grows, not on every build.
  build: { chunkSizeWarningLimit: 650 },
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": apiProxy,
      "/health": apiProxy,
      "/version": apiProxy,
    },
  },
});
