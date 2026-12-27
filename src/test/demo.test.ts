import { describe, it, expect } from "vitest";
import { addSpace, saveNote, seed } from "../../demo1/src/features/demo/service";
describe("Demo 数据隔离和输入边界", () => {
  it("创建独立空间，不覆盖原数据", () => {
    const next = addSpace(seed, { name: "家人", type: "family" });
    expect(next.spaces).toHaveLength(3);
    expect(seed.spaces).toHaveLength(2);
  });
  it("拒绝空内容和无权空间", () => {
    expect(() =>
      saveNote(seed, "garden", { content: " ", mood: "平静" }),
    ).toThrow();
    expect(() =>
      saveNote(seed, "unknown", { content: "hello", mood: "平静" }),
    ).toThrow();
  });
  it("更新笔记时检查所属空间", () => {
    const next = saveNote(seed, "garden", { content: "仅花园", mood: "平静" });
    expect(() =>
      saveNote(
        next,
        "home",
        { content: "跨空间改写", mood: "平静" },
        next.notes[0].id,
      ),
    ).toThrow();
    expect(next.notes.filter((n) => n.relationship_id === "home")).toEqual(
      seed.notes.filter((n) => n.relationship_id === "home"),
    );
  });
  it("拒绝超长与非法关系", () => {
    expect(() => addSpace(seed, { name: "x", type: "group" })).toThrow();
    expect(() =>
      saveNote(seed, "garden", { content: "x".repeat(4001), mood: "平静" }),
    ).toThrow();
  });
});
