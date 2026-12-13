import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const productionRoot = fileURLToPath(new URL("../src/", import.meta.url))
  .replaceAll("\\", "/")
  .toLowerCase();

export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  cacheDir: fileURLToPath(new URL("../node_modules/.vite-demo1/", import.meta.url)),
  optimizeDeps: { entries: ["index.html"] },
  // Demo has no access to the production environment or backend credentials.
  envDir: fileURLToPath(new URL("./environment", import.meta.url)),
  publicDir: fileURLToPath(new URL("../public", import.meta.url)),
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "demo-boundary",
      generateBundle() {
        for (const id of this.getModuleIds()) {
          const normalized = id.replaceAll("\\", "/").toLowerCase();
          if (
            normalized.includes(productionRoot) ||
            normalized.includes("/node_modules/@supabase/")
          )
            this.error(
              "Demo must not bundle production modules or a cloud client: " +
                id,
            );
        }
      },
    },
  ],
});
