import { describe, expect, it } from "vitest";
import {
  createForegroundThrottle,
  formatErrorCode,
  hapticLight,
  hapticSelection,
  syncNativeStatusBar,
} from "../lib/native-ux";

describe("原生质感与前景同步节流工具（native-ux）", () => {
  it("Web 环境下 syncNativeStatusBar / hapticLight / hapticSelection 安全静默无报错", async () => {
    await expect(syncNativeStatusBar("light")).resolves.toBeUndefined();
    await expect(syncNativeStatusBar("dark")).resolves.toBeUndefined();
    expect(() => hapticLight()).not.toThrow();
    expect(() => hapticSelection()).not.toThrow();
  });

  it("foreground 节流器在最小间隔内抑制重复刷新，超过间隔后放行", () => {
    const gate = createForegroundThrottle(15_000);
    expect(gate.shouldSync(100_000)).toBe(true);
    expect(gate.shouldSync(105_000)).toBe(false);
    expect(gate.shouldSync(114_999)).toBe(false);
    expect(gate.shouldSync(115_000)).toBe(true);
    gate.markSynced(200_000);
    expect(gate.shouldSync(210_000)).toBe(false);
    expect(gate.shouldSync(215_000)).toBe(true);
  });

  it("formatErrorCode 返回短小稳定的排查码，不泄露原始报错文本或堆栈", () => {
    const err = new TypeError("Cannot read properties of undefined (reading 'secret_token')");
    const code1 = formatErrorCode(err);
    const code2 = formatErrorCode(err);
    expect(code1).toBe(code2);
    expect(code1).toMatch(/^ZJ-[0-9A-Z]{5}$/);
    expect(code1).not.toContain("secret_token");
  });
});
