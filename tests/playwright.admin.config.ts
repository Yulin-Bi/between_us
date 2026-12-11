import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e-admin",
  use: { headless: true, viewport: { width: 1440, height: 900 } },
});
