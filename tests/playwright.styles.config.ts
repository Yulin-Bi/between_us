import { defineConfig } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";

export default defineConfig({
  testDir: "./e2e-styles",
  workers: 3,
  timeout: 30000,
  snapshotPathTemplate: "{testDir}/snapshots/{projectName}/{arg}{ext}",
  outputDir: "../.tmp-build/style-results",
  expect: { toHaveScreenshot: { maxDiffPixels: 0, animations: "disabled" } },
  use: {
    baseURL: "http://127.0.0.1:5180",
    headless: true,
    reducedMotion: "reduce",
  },
  webServer: {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    command: "npm run dev -- --port 5180 --strictPort",
    url: "http://127.0.0.1:5180",
    env: {
      VITE_SUPABASE_URL: "http://127.0.0.1:54321",
      VITE_SUPABASE_PUBLISHABLE_KEY: "local-style-fixture",
      VITE_AGENT_SERVER_URL: "",
    },
    reuseExistingServer: false,
  },
  projects: [375, 390, 1440].flatMap((width) =>
    (["light", "dark"] as const).map((colorScheme) => ({
      name: `${width}-${colorScheme}`,
      use: { viewport: { width, height: 900 }, colorScheme },
    })),
  ),
});
