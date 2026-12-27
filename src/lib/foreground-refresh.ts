import type { Query, QueryClient } from "@tanstack/react-query";

// A fresh cached list is not proof that the user still has access to it.
const authorization = new Set([
  "spaces", "space-members", "relationship-members", "member-names",
  "ai-permissions", "advice-settings", "deletion-request", "memory-consents",
  "shared-memory", "shared-memory-overview", "personal-memory",
]);

function deep(query: Query) {
  const data = query.state.data as { pages?: unknown[]; pageParams?: unknown[] } | undefined;
  return Array.isArray(data?.pageParams) && Array.isArray(data?.pages) && data.pages.length > 1;
}

function accessCheck(query: Query) {
  return authorization.has(String(query.queryKey[0])) && query.queryKey[2] !== "portraits";
}

// Reset an entire cursor chain, never splice a new first page onto old cursors.
// Match the captured query objects so navigation or logout cannot restart a
// different screen's requests. resetQueries runs its predicate a second time
// after clearing pages, so don't test the length inside that predicate.
export async function restartLists(client: QueryClient, hashes: string[]) {
  const selected = new Set(
    client.getQueryCache().findAll({ type: "active" })
      .filter((query) => hashes.includes(query.queryHash) && deep(query)),
  );
  if (selected.size) {
    await client.resetQueries({ type: "active", predicate: (query) => selected.has(query) });
  }
}

export async function refreshForeground(client: QueryClient): Promise<string[]> {
  const active = client.getQueryCache().findAll({ type: "active" });
  // A calendar can contain notes from multiple spaces and both review scopes
  // without any separate grant query mounted. Drop old pages before resuming
  // and fetch only the current month and the first page of the selected day.
  const calendars = new Set(active.filter((query) => query.queryKey[0] === "life-calendar"));
  const lists = active.filter((query) => !calendars.has(query) && deep(query));
  const grants = active.filter(accessCheck).map((query) => ({
    query,
    before: query.state.data,
  }));
  const calendarRefresh = calendars.size
    ? client.resetQueries({ type: "active", predicate: (query) => calendars.has(query) })
    : undefined;
  await Promise.all([calendarRefresh, client.refetchQueries(
    {
      type: "active",
      predicate: (query) =>
        !calendars.has(query) && !deep(query) &&
        (accessCheck(query) || query.isStale() || query.state.status === "error"),
    },
    { cancelRefetch: false },
  )]);
  // React Query retains references for structurally unchanged JSON. On a
  // changed authorization snapshot, discard affected history immediately.
  const changed = grants.some(({ query, before }) =>
    before !== undefined &&
    query.isActive() &&
    (query.state.status === "error" || query.state.data !== before),
  );
  const pending: string[] = [];
  const reset: string[] = [];
  for (const query of lists) {
    if (!query.isActive() || !deep(query)) continue;
    const kind = String(query.queryKey[0]);
    if (changed && !["plaza-posts", "plaza-comments", "personal-items"].includes(kind)) {
      reset.push(query.queryHash);
    } else if (query.isStale() || query.state.status === "error") {
      pending.push(query.queryHash);
    }
  }
  if (reset.length) await restartLists(client, reset);
  return pending;
}
