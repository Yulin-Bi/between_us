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
  // Keep the demo below esbuild's large-file handoff per chunk on Windows.
  // The demo stays independent of the production application and its env.
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("/node_modules/")) return;
          if (/\/(react|react-dom|scheduler|react-router[^/]*)\//.test(id))
            return "vendor-react";
          if (id.includes("/@phosphor-icons/")) return "vendor-icons";
          if (id.includes("/zod/")) return "vendor-zod";
          return "vendor";
        },
      },
    },
  },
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
