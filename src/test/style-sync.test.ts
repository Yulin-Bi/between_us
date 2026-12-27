import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const srcStyles = resolve("src/styles");
const demoStyles = resolve("demo1/src/styles");

const normalize = (text: string) => text.replace(/\r\n/g, "\n");

describe("正式前端与 demo1 主题样式同步校验", () => {
  it("demo1-art.css 与 theme/*.css 与正式前端完全一致（运行 npm run sync:styles 保持同步）", () => {
    expect(normalize(readFileSync(join(demoStyles, "demo1-art.css"), "utf8"))).toBe(
      normalize(readFileSync(join(srcStyles, "demo1-art.css"), "utf8")),
    );

    const srcPartials = readdirSync(join(srcStyles, "theme"))
      .filter((f) => f.endsWith(".css"))
      .sort();
    const demoPartials = readdirSync(join(demoStyles, "theme"))
      .filter((f) => f.endsWith(".css"))
      .sort();

    expect(demoPartials).toEqual(srcPartials);
    for (const file of srcPartials) {
      expect(
        normalize(readFileSync(join(demoStyles, "theme", file), "utf8")),
        file,
      ).toBe(normalize(readFileSync(join(srcStyles, "theme", file), "utf8")));
    }
  });
});
