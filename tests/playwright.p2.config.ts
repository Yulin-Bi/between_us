import { defineConfig } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";
export default defineConfig({
  testDir: "./e2e-p2",
  use: { baseURL: "http://127.0.0.1:5177", headless: true },
  webServer: {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    command: "npm run build -- --outDir .tmp-build/e2e-p2-web && npm exec vite preview -- --host 127.0.0.1 --port 5177 --strictPort --outDir .tmp-build/e2e-p2-web",
    url: "http://127.0.0.1:5177",
    reuseExistingServer: false,
    timeout: 120_000,
    env: {
      VITE_SUPABASE_URL: "https://p2-fixture.supabase.co",
      VITE_SUPABASE_PUBLISHABLE_KEY: "test-publishable-key",
      VITE_AGENT_SERVER_URL: "https://p2-agent.fixture.invalid",
      VITE_PUBLIC_WEB_URL: "https://p2-web.fixture.invalid",
    },
  },
  projects: [
    { name: "mobile375", use: { viewport: { width: 375, height: 812 } } },
    { name: "mobile390", use: { viewport: { width: 390, height: 844 } } },
  ],
});
