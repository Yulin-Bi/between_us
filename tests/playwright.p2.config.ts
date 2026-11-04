import { defineConfig } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";
export default defineConfig({
  testDir: "./e2e-p2",
  use: { baseURL: "http://127.0.0.1:5177", headless: true },
  webServer: {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    command: "npm run dev -- --port 5177 --strictPort",
    url: "http://127.0.0.1:5177",
    reuseExistingServer: false,
    env: {
      VITE_SUPABASE_URL: "https://p2-fixture.supabase.co",
      VITE_SUPABASE_PUBLISHABLE_KEY: "test-publishable-key",
    },
  },
  projects: [
    { name: "mobile375", use: { viewport: { width: 375, height: 812 } } },
    { name: "mobile390", use: { viewport: { width: 390, height: 844 } } },
  ],
});
