import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import ts from "typescript";
import { expect, test } from "vitest";

function sources(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) => {
    const path = join(root, entry.name);
    if (entry.isDirectory()) return entry.name === "test" ? [] : sources(path);
    return /\.(tsx?|css)$/.test(path) && !path.endsWith(".test.ts")
      ? [path]
      : [];
  });
}

test.each(["src", "demo1/src"])(
  "%s keeps relative imports inside its application",
  (directory) => {
    const root = resolve(directory);
    for (const file of sources(root)) {
      const source = readFileSync(file, "utf8");
      const imports = file.endsWith(".css")
        ? [...source.matchAll(/@import\s+["']([^"']+)["']/g)].map(
            (match) => match[1],
          )
        : ts.preProcessFile(source).importedFiles.map((item) => item.fileName);
      for (const specifier of imports.filter((item) => item.startsWith("."))) {
        const path = relative(root, resolve(dirname(file), specifier));
        expect(
          path === ".." || path.startsWith(".." + sep),
          `${file}: ${specifier}`,
        ).toBe(false);
      }
    }
  },
);

test("Demo has no executable Supabase SDK imports or production environment access", () => {
  for (const file of sources(resolve("demo1/src")).filter((file) =>
    /\.tsx?$/.test(file),
  )) {
    const content = readFileSync(file, "utf8");
    const source = ts.createSourceFile(
      file,
      content,
      ts.ScriptTarget.Latest,
      true,
    );
    source.forEachChild((node) => {
      if (
        ts.isImportDeclaration(node) &&
        ts.isStringLiteral(node.moduleSpecifier) &&
        node.moduleSpecifier.text.startsWith("@supabase/")
      ) {
        expect(node.importClause?.isTypeOnly, file).toBe(true);
      }
    });
    expect(content, file).not.toMatch(/import\.meta\.env\.VITE_SUPABASE/);
  }
});
