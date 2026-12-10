import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";

const demoRoot = fileURLToPath(new URL("./demo/", import.meta.url))
  .replaceAll("\\", "/")
  .toLowerCase();
export default defineConfig({
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (
            id.includes("/react/") ||
            id.includes("/react-dom/") ||
            id.includes("/scheduler/") ||
            id.includes("/react-router")
          ) {
            return "vendor-react";
          }
          if (id.includes("/@supabase/")) return "vendor-supabase";
          if (id.includes("/@tanstack/")) return "vendor-query";
          if (id.includes("/zod/")) return "vendor-zod";
          if (id.includes("/@phosphor-icons/")) return "vendor-icons";
          return "vendor-misc";
        },
      },
    },
  },
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "production-boundary",
      generateBundle() {
        for (const id of this.getModuleIds()) {
          if (id.replaceAll("\\", "/").toLowerCase().includes(demoRoot))
            this.error("Production must not bundle Demo modules: " + id);
        }
      },
    },
  ],
});
