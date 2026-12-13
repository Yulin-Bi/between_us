const BJ_OFFSET_MS = 8 * 60 * 60 * 1000;

/** 返回 ISO 时间对应的北京时间 YYYY-MM-DD。 */
export function beijingDateKey(iso: string): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return iso.slice(0, 10);
  return new Date(ts + BJ_OFFSET_MS).toISOString().slice(0, 10);
}

/** 将 YYYY-MM-DD 转为面向用户的友好日期标题（今天 / 昨天 / M月D日 / YYYY年M月D日）。 */
export function friendlyDateLabel(dateKey: string, nowMs = Date.now()): string {
  const todayKey = new Date(nowMs + BJ_OFFSET_MS).toISOString().slice(0, 10);
  if (dateKey === todayKey) return "今天";
  const yesterdayKey = new Date(nowMs + BJ_OFFSET_MS - 86_400_000)
    .toISOString()
    .slice(0, 10);
  if (dateKey === yesterdayKey) return "昨天";
  const parts = dateKey.split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return dateKey;
  const [y, m, d] = parts;
  const currentYear = Number(todayKey.slice(0, 4));
  return y === currentYear ? `${m}月${d}日` : `${y}年${m}月${d}日`;
}

export type DateGroup<T> = {
  key: string;
  label: string;
  items: T[];
};

/** 将北京时间 YYYY-MM-DD 转为精确的 UTC ISO 查询区间 [start, end)。 */
export function beijingDayRangeUtc(dateKey: string): {
  start: string;
  end: string;
} {
  const startMs = Date.parse(`${dateKey}T00:00:00+08:00`);
  const endMs = startMs + 86_400_000;
  return {
    start: new Date(startMs).toISOString(),
    end: new Date(endMs).toISOString(),
  };
}

/** 将北京时间 YYYY-MM 转为精确的 UTC ISO 月度查询区间 [start, end)。 */
export function beijingMonthRangeUtc(month: string): {
  start: string;
  end: string;
} {
  const [y, m] = month.split("-").map(Number);
  const startMs = Date.parse(
    `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-01T00:00:00+08:00`,
  );
  const nextMonth = m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, "0")}`;
  const endMs = Date.parse(`${nextMonth}-01T00:00:00+08:00`);
  return {
    start: new Date(startMs).toISOString(),
    end: new Date(endMs).toISOString(),
  };
}

/** 保持原列表顺序，按北京时间自然日分组。 */
export function groupByDate<T extends { created_at: string }>(
  items: T[],
): DateGroup<T>[] {
  const groups: DateGroup<T>[] = [];
  for (const item of items) {
    const key = beijingDateKey(item.created_at);
    const last = groups[groups.length - 1];
    if (last && last.key === key) {
      last.items.push(item);
    } else {
      groups.push({ key, label: friendlyDateLabel(key), items: [item] });
    }
  }
  return groups;
}
