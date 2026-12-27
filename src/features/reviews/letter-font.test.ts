import { afterEach, describe, expect, it, vi } from "vitest";
import {
  _resetLetterFontForTest,
  loadLetterFont,
  waitForLetterFontReady,
} from "./letter-font";

describe("letter-font loader resilience", () => {
  afterEach(() => {
    vi.useRealTimers();
    _resetLetterFontForTest();
  });

  it("clears pending state on failure so letters never hang and retries can succeed", async () => {
    let calls = 0;
    _resetLetterFontForTest(() => {
      calls += 1;
      if (calls === 1) return Promise.reject(new Error("CSS preload failed"));
      return Promise.resolve({});
    });

    const first = await loadLetterFont();
    expect(first).toBe(false);

    const second = await loadLetterFont();
    expect(second).toBe(true);
    expect(calls).toBe(2);

    // Once loaded, subsequent calls reuse cached success without re-importing.
    const third = await loadLetterFont();
    expect(third).toBe(true);
    expect(calls).toBe(2);
  });

  it("resolves waitForLetterFontReady after fallbackMs when font CSS stalls", async () => {
    vi.useFakeTimers();
    _resetLetterFontForTest(() => new Promise(() => {}));

    let done = false;
    const promise = waitForLetterFontReady(450).then((ok) => {
      done = true;
      return ok;
    });

    await vi.advanceTimersByTimeAsync(400);
    expect(done).toBe(false);

    await vi.advanceTimersByTimeAsync(60);
    expect(done).toBe(true);
    expect(await promise).toBe(false);
  });

  it("resolves immediately when font CSS fails without waiting for fallbackMs", async () => {
    vi.useFakeTimers();
    _resetLetterFontForTest(() => Promise.reject(new Error("404")));

    const ok = await waitForLetterFontReady(5000);
    expect(ok).toBe(false);
  });
});
