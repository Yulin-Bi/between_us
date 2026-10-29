export type ReviewResult = { title: string; summary: string; advice: string };
export type ReviewContext = {
  scope: string;
  records: Record<string, unknown>[];
  previous_review: Record<string, unknown> | null;
  period_start: string;
  period_end: string;
  confirmed_preferences?: { field: string; content: string }[];
  personal_patterns?: {content:string}[];
};

// Bound each prompt, not the number of source records. Never silently drop text.
function batches(items: Record<string, unknown>[], budget = 12000) {
  const result: Record<string, unknown>[][] = [];
  let batch: Record<string, unknown>[] = [], size = 0;
  for (const item of items) {
    const length = JSON.stringify(item).length;
    if (batch.length && size + length > budget) {
      result.push(batch); batch = []; size = 0;
    }
    batch.push(item); size += length;
  }
  if (batch.length) result.push(batch);
  return result;
}

export async function generateContinuousReview(
  context: ReviewContext,
  provider: { review(context: unknown): Promise<ReviewResult> },
): Promise<ReviewResult | null> {
  if (!context.records.length) return null;
  let parts = context.records;
  let reduced = false;
  while (batches(parts).length > 1) {
    const groups = batches(parts);
    const next: Record<string, unknown>[] = [];
    // Bounded concurrency; failure aborts the entire review so partial work is never published.
    for (let offset = 0; offset < groups.length; offset += 3) {
      const summaries = await Promise.all(groups.slice(offset, offset + 3).map(records => provider.review({
        scope: context.scope, stage: "partial_summary", records,
        period_start: context.period_start, period_end: context.period_end,
      })));
      next.push(...summaries);
    }
    if (next.length >= parts.length) throw Error("REVIEW_CONTEXT_TOO_LARGE");
    parts = next;
    reduced = true;
  }
  return provider.review({
    scope: context.scope, previous_review: context.previous_review,
    ...(reduced ? { cycle_summaries: parts } : { records: parts }),
    period_start: context.period_start, period_end: context.period_end,
    ...(context.confirmed_preferences?.length ? { confirmed_preferences: context.confirmed_preferences } : {}),
    ...(context.personal_patterns?.length ? { personal_patterns: context.personal_patterns } : {}),
  });
}
