import { describe, expect, it } from "vitest";
import { formatPlazaDate } from "./data";

describe("formatPlazaDate", () => {
  const now = Date.parse("2026-12-15T12:00:00+08:00");

  it("formats same-year dates as M月D日 without relative wording", () => {
    expect(formatPlazaDate(Date.parse("2026-12-15T11:59:00+08:00"), now)).toBe(
      "12月15日",
    );
    expect(formatPlazaDate(Date.parse("2026-12-12T08:30:00+08:00"), now)).toBe(
      "12月12日",
    );
    expect(formatPlazaDate(Date.parse("2026-01-03T00:10:00+08:00"), now)).toBe(
      "1月3日",
    );
  });

  it("formats cross-year dates with the full year", () => {
    expect(formatPlazaDate(Date.parse("2025-12-15T20:00:00+08:00"), now)).toBe(
      "2025年12月15日",
    );
    expect(formatPlazaDate(Date.parse("2025-12-31T23:59:00+08:00"), now)).toBe(
      "2025年12月31日",
    );
  });

  it("uses Asia/Shanghai timezone across UTC midnight boundaries", () => {
    // 2025-12-31T16:30:00Z is 2026-01-01 00:30 Beijing time (same year as 2026)
    expect(formatPlazaDate(Date.parse("2025-12-31T16:30:00Z"), now)).toBe(
      "1月1日",
    );
    // 2025-12-31T15:30:00Z is 2025-12-31 23:30 Beijing time (prior year)
    expect(formatPlazaDate(Date.parse("2025-12-31T15:30:00Z"), now)).toBe(
      "2025年12月31日",
    );
  });
});
