import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Unit tests only (jsdom). Kept apart from vite.config.ts so the dev-server settings there
export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
});
