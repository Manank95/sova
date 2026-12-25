import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Unit tests only (jsdom). Kept apart from vite.config.ts so the dev-server settings there
// stay untouched. Browser smoke tests are a later milestone (Playwright in its container).
export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    testTimeout: 20_000,
  },
});
