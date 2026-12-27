import { z } from "zod";
import { requireClient } from "./api";
import { forOwner } from "./session-boundary";

type CalendarFilter =
  | { source: "memo" | "todo" | "advice" }
  | { source: "notes"; relationshipId: string }
  | { source: "cards"; relationshipId: string; filter: "sent" | "received" | "all" };

const labels = {
  memo: "备忘",
  todo: "备忘",
  advice: "建议",
  notes: "情绪记录",
  cards: "心意卡",
};
// A one-column TABLE result can be serialized as SETOF date (scalars)
// or as rows when the gateway explicitly selects the day column.
const days = z.array(z.union([
  z.iso.date(),
  z.object({ day: z.iso.date() }).transform((row) => row.day),
])).max(31);

export async function fetchCalendarActiveDays(
  user: string | null,
  month: string,
  options: CalendarFilter,
  signal: AbortSignal,
) {
  const db = requireClient();
  const { data, error } = await forOwner(
    db,
    user,
    db.rpc("calendar_active_days", {
      p_month: month + "-01",
      p_source: options.source,
      p_relationship_id: "relationshipId" in options ? options.relationshipId : null,
      p_filter: options.source === "cards" ? options.filter : null,
    }).abortSignal(signal),
  );
  const result = days.safeParse(data);
  if (error || !result.success || result.data.some((day) => !day.startsWith(month + "-")))
    throw Error(labels[options.source] + "日期读取失败，请重试。");
  return new Set(result.data);
}
