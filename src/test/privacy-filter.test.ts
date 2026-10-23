import { describe, it, expect } from "vitest";
import { containsPrivateDisclosure } from "../../supabase/functions/_shared/privacy-filter";
describe("公共提案保守过滤", () => {
  it("拒绝来源归因、隐藏数值和私人原文片段", () => {
    expect(containsPrivateDisclosure("用户 A 认为应该改变", [])).toBe(true);
    expect(containsPrivateDisclosure("预算是 1234", [])).toBe(true);
    expect(
      containsPrivateDisclosure("建议尊重我不想让家里知道的秘密", [
        { approved_brief: "我不想让家里知道的秘密" },
      ]),
    ).toBe(true);
  });
  it("允许不归因的粗粒度建议", () => {
    expect(
      containsPrivateDisclosure("一起确认双方方便的时间", [
        { approved_brief: "希望周末可以安静休息" },
      ]),
    ).toBe(false);
  });
});
