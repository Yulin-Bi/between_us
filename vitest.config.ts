import { defineConfig } from "vitest/config";
export default defineConfig({
  cacheDir: "node_modules/.vite-test",
  // Each database suite brings up its own PostgreSQL WASM instance.
  test: { include: ["src/**/*.test.ts"], maxWorkers: 4 },
});
