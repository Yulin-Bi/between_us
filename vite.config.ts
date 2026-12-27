import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";
import { responsiveImages } from "./scripts/responsive-images";

const demoRoot = fileURLToPath(new URL("./demo1/", import.meta.url))
  .replaceAll("\\", "/")
  .toLowerCase();
export default defineConfig(({ command, mode }) => {
  if (command === "build") {
    const env = loadEnv(mode, process.cwd(), "VITE_");
    const requiredUrls = [
      "VITE_SUPABASE_URL",
      "VITE_AGENT_SERVER_URL",
      "VITE_PUBLIC_WEB_URL",
    ];
    const invalid = requiredUrls.filter((key) => {
      try {
        const url = new URL(env[key]);
        return (
          !["https:", "http:"].includes(url.protocol) ||
          !!url.username ||
          !!url.password
        );
      } catch {
        return true;
      }
    });
    if (!env.VITE_SUPABASE_PUBLISHABLE_KEY?.trim())
      invalid.push("VITE_SUPABASE_PUBLISHABLE_KEY");
    if (invalid.length)
      throw Error(
        `Missing or invalid public build configuration: ${invalid.join(", ")}`,
      );
  }
  return {
    cacheDir: "node_modules/.vite-web",
    optimizeDeps: { entries: ["index.html"] },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes("node_modules")) return;
            // Let Rollup keep member-only icons out of the initial React chunk.
            // @phosphor-icons/react also contains the "/react/" segment.
            if (id.includes("/@phosphor-icons/")) return;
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
            return "vendor-misc";
          },
        },
      },
    },
    plugins: [
      responsiveImages(),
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
  };
});
