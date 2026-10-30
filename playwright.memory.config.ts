import { defineConfig } from "@playwright/test";

// UI contract tests use a local, intercepted backend. They never send requests
// to the linked cloud project or consume model quota.
export default defineConfig({
  testDir: "./e2e-memory",
  workers: 2,
  use: { baseURL: "http://127.0.0.1:5176", headless: true },
  webServer: {
    command: "npm run dev -- --port 5176 --strictPort",
    url: "http://127.0.0.1:5176",
    reuseExistingServer: false,
    env: {
      VITE_DEMO_MODE: "false",
      VITE_SUPABASE_URL: "http://127.0.0.1:54321",
      VITE_SUPABASE_PUBLISHABLE_KEY: "local-ui-test-key",
    },
  },
  projects: [375, 390].map((width) => ({
    name: `memory-${width}`,
    use: { viewport: { width, height: 844 } },
  })),
});
