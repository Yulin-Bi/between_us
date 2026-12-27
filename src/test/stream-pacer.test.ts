import { describe, expect, it } from "vitest";
import {
  nextPaintLength,
  PAINT_INTERVAL_MS,
  safeSliceEnd,
} from "../features/assistant/chat/stream-pacer";

describe("stream pacer", () => {
  it("以固定间隔推进，渲染次数与帧率一致", () => {
    let shown = 0;
    const target = 900;
    let paints = 0;
    const startedAt = 0;
    for (let now = startedAt; now < 3000; now += PAINT_INTERVAL_MS) {
      const next = nextPaintLength(shown, target, PAINT_INTERVAL_MS);
      if (next !== shown) paints++;
      shown = next;
    }
    // 3 秒 / 64ms ≈ 46 帧；不应出现"每 30ms 一次"的 100 次量级。
    expect(paints).toBeLessThanOrEqual(50);
    expect(shown).toBeGreaterThan(0);
  });

  it("长回复会加速追赶，不会线性拖尾", () => {
    const target = 3000;
    // 第一帧就落后 3000 字：应明显超过基础步长（64ms × 0.048 ≈ 3 字）。
    const first = nextPaintLength(0, target, PAINT_INTERVAL_MS);
    expect(first).toBeGreaterThan(100);
    // 背压很大时，约 150 帧内收敛；纯线性推进需要 1000 帧左右。
    let shown = 0;
    let frames = 0;
    while (shown < target && frames < 300) {
      shown = nextPaintLength(shown, target, PAINT_INTERVAL_MS);
      frames++;
    }
    expect(shown).toBe(target);
    expect(frames).toBeLessThan(150);
  });

  it("目标变短时不会回退", () => {
    expect(nextPaintLength(50, 20, PAINT_INTERVAL_MS)).toBe(50);
  });

  it("不会把代理对截成半个字符", () => {
    const text = "好🙂";
    expect(safeSliceEnd(text, 1)).toBe(1);
    expect(safeSliceEnd(text, 2)).toBe(3);
    expect(safeSliceEnd(text, 3)).toBe(3);
  });
});
