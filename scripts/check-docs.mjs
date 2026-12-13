import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const evidenceRoots = ["docs/audit-assets", "docs/screenshots"].map((path) => resolve(root, path));
const within = (path, directory) => path === directory || path.startsWith(directory + sep);
const display = (path) => relative(root, path).replaceAll("\\", "/");

function documents(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(directory, entry.name);
    if (evidenceRoots.some((directory) => within(path, directory))) return [];
    if (entry.isDirectory()) return documents(path);
    if (/^PROJECT_AUDIT_.*\.md$/i.test(entry.name)) return [];
    return entry.name.endsWith(".md") ? [path] : [];
  });
}

const defaults = [
  "README.md",
  "demo1/README.md",
  "src/styles/README.md",
  "tests/e2e-styles/README.md",
  "supabase/tests/README.md",
].map((path) => resolve(root, path));
const files = process.argv.length > 2
  ? process.argv.slice(2).map((path) => resolve(path))
  : [...defaults, ...documents(resolve(root, "docs"))];

let checked = 0;
const errors = [];
const optional = new Set();
for (const file of files) {
  if (!existsSync(file)) {
    errors.push(`${display(file)}: document does not exist`);
    continue;
  }
  // Code examples are not document links. Keep line breaks for useful error locations.
  const content = readFileSync(file, "utf8").replace(
    /^(`{3,}|~{3,})[^\n]*\n[\s\S]*?^\1\s*$/gm,
    (block) => block.replace(/[^\n]/g, " "),
  );
  const links = [
    ...content.matchAll(/!?\[[^\]\n]*\]\((<[^>]+>|[^)\n]+)\)/g),
    ...content.matchAll(/^\s*\[[^\]\n]+\]:\s*(<[^>]+>|\S+)/gm),
  ];
  for (const link of links) {
    const href = link[1].replace(/^<([^>]+)>.*$/, "$1").replace(/\s+["'][\s\S]*$/, "");
    if (!href || href.startsWith("#") || /^[a-z][\w+.-]*:/i.test(href) || href.startsWith("//")) continue;
    const path = decodeURIComponent(href.split(/[?#]/)[0]).replace(/:\d+(?::\d+)?$/, "");
    if (!path) continue;
    checked++;
    const target = path.startsWith("/") ? resolve(root, path.slice(1)) : resolve(dirname(file), path);
    if (existsSync(target)) continue;
    if (evidenceRoots.some((directory) => within(target, directory))) {
      optional.add(display(target));
      continue;
    }
    const line = content.slice(0, link.index).split("\n").length;
    errors.push(`${display(file)}:${line}: missing ${href}`);
  }
}

for (const error of errors) console.error(error);
console.log(`Checked ${files.length} Markdown files and ${checked} local file links; ${errors.length} broken links.`);
if (optional.size) console.log(`${optional.size} optional local evidence files are absent (Git-ignored audit assets/screenshots).`);
if (errors.length) process.exitCode = 1;
