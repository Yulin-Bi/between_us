import { defineConfig } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";
export default defineConfig({
  testDir: "./e2e-live",
  workers: 1,
  timeout: 180000,
  webServer: {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    command: "npm run dev -- --port 5173 --strictPort",
    url: "http://127.0.0.1:5173",
    reuseExistingServer: true,
  },
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    headless: true,
    trace: "off",
    screenshot: "off",
    video: "off",
  },
});
