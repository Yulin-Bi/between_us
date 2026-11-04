import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";

const demoRoot = fileURLToPath(new URL("./demo/", import.meta.url))
  .replaceAll("\\", "/")
  .toLowerCase();
export default defineConfig({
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
