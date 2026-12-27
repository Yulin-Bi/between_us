import { defineConfig } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";
export default defineConfig({
  testDir: "./e2e",
  use: { baseURL: "http://127.0.0.1:5179", headless: true },
  webServer: {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    command:
      "npm exec vite build -- --config demo1/vite.config.ts --outDir ../.tmp-build/e2e-demo-web --emptyOutDir && npm exec vite preview -- --config demo1/vite.config.ts --host 127.0.0.1 --port 5179 --strictPort --outDir ../.tmp-build/e2e-demo-web",
    url: "http://127.0.0.1:5179",
    reuseExistingServer: false,
    timeout: 120_000,
  },
  projects: [
    { name: "mobile", use: { viewport: { width: 390, height: 844 } } },
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
  ],
});
