import { copyFileSync, mkdirSync, readdirSync, rmSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const srcStyles = resolve(root, "src/styles");
const demoStyles = resolve(root, "demo1/src/styles");

const srcThemeDir = join(srcStyles, "theme");
const demoThemeDir = join(demoStyles, "theme");

mkdirSync(demoThemeDir, { recursive: true });

// Remove stale theme partials in demo1 that no longer exist in src
const srcFiles = new Set(
  readdirSync(srcThemeDir).filter((f) => f.endsWith(".css")).sort(),
);
for (const existing of readdirSync(demoThemeDir)) {
  if (existing.endsWith(".css") && !srcFiles.has(existing)) {
    rmSync(join(demoThemeDir, existing));
  }
}

for (const file of srcFiles) {
  copyFileSync(join(srcThemeDir, file), join(demoThemeDir, file));
}
copyFileSync(
  join(srcStyles, "demo1-art.css"),
  join(demoStyles, "demo1-art.css"),
);

console.log(
  `Synced demo1-art.css + ${srcFiles.size} theme partials from src/styles to demo1/src/styles.`,
);
