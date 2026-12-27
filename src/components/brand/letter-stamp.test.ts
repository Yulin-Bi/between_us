import { describe, expect, it } from "vitest";
import { chooseLetterStamp } from "./letter-stamp";

describe("狗猫邮政局素材选择", () => {
  it("相同信件 ID 刷新后选择不变", () => {
    const expected = chooseLetterStamp("welcome", "memo-2026-10-21");
    expect(chooseLetterStamp("welcome", "memo-2026-10-21")).toBe(expected);
  });
  it("不会跨信件类型混用主题素材", () => {
    expect(["life-calendar", "life-note"]).toContain(chooseLetterStamp("life", "record-47"));
    expect(["emotion-heart", "emotion-moon"]).toContain(chooseLetterStamp("emotion", "record-47"));
    expect(["invitation-coffee", "invitation-calendar"]).toContain(chooseLetterStamp("invitation", "record-47"));
    expect(["note-letter", "note-brand"]).toContain(chooseLetterStamp("note", "record-47"));
  });
});
