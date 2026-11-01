import { ApiError } from "../errors.ts";
import type { ExtractionContext } from "./extraction-contract.ts";

function dateString(date: Date) {
  return date.toISOString().slice(0, 10);
}
export function observationAnchors(at: string) {
  const observed = new Date(at);
  if (!Number.isFinite(observed.getTime()))
    throw new ApiError("STALE_CONTEXT", 409);
  const day = observed.toLocaleDateString("en-CA", {
    timeZone: "Asia/Shanghai",
  });
  const midnight = new Date(day + "T00:00:00Z");
  const offset = (days: number) =>
    new Date(midnight.getTime() + days * 86400000);
  const weekday = (midnight.getUTCDay() + 6) % 7;
  return {
    observation_date: day,
    yesterday: dateString(offset(-1)),
    tomorrow: dateString(offset(1)),
    previous_week: {
      start: dateString(offset(-weekday - 7)),
      end: dateString(offset(-weekday - 1)),
    },
  };
}

// Keep database references in the checked server context, outside model input.
// Comparison prose is background for deduplication, never new evidence.
export function buildExtractionInput(context: ExtractionContext) {
  const input = {
    scope: context.scope,
    job_kind: context.job_kind,
    source_table: context.source_table,
    records: context.records.map((r) => ({
      ...r,
      ...observationAnchors(r.at),
    })),
    comparisons: context.comparisons.map((m, index) => ({
      reference: `C${index + 1}`,
      type: m.type,
      tag: m.tag,
      content: m.content,
    })),
  };
  if (new TextEncoder().encode(JSON.stringify(input)).length > 65536)
    throw new ApiError("CONTEXT_TOO_LARGE", 422);
  return input;
}
