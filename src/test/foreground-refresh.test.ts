import { expect, it } from "vitest";
import { InfiniteQueryObserver, QueryClient, QueryObserver } from "@tanstack/react-query";
import { refreshForeground, restartLists } from "../lib/foreground-refresh";

function list(size: number, stale: boolean, key = "plaza-posts") {
  const client = new QueryClient({ defaultOptions: {
    queries: { retry: false, refetchOnReconnect: false, staleTime: stale ? 0 : 120_000 },
  } });
  const queryKey = [key, "fixture"];
  const pages = Array.from({ length: size }, (_, i) => i);
  const cached = { pages, pageParams: [...pages] };
  const calls: number[] = [];
  client.setQueryData(queryKey, cached);
  const observer = new InfiniteQueryObserver(client, {
    queryKey,
    refetchOnMount: false,
    initialPageParam: 0,
    getNextPageParam: (last: number) => last + 1,
    queryFn: async ({ pageParam }) => { calls.push(pageParam); return pageParam; },
  });
  const off = observer.subscribe(() => {});
  return {
    client, queryKey, calls, cached,
    close: () => { off(); client.clear(); },
  };
}

it.each([1, 8, 20])("preserves all %i fresh pages on foreground", async (size) => {
  const t = list(size, false);
  expect(await refreshForeground(t.client)).toEqual([]);
  expect(t.calls).toEqual([]);
  expect(t.client.getQueryData(t.queryKey)).toEqual(t.cached);
  t.close();
});

it.each([1, 8, 20])("bounds reads with %i stale pages, including manual refresh", async (size) => {
  const t = list(size, true);
  const pending = await refreshForeground(t.client);
  expect(pending).toHaveLength(size > 1 ? 1 : 0);
  expect(t.calls).toEqual(size > 1 ? [] : [0]);
  expect(t.client.getQueryData(t.queryKey)).toEqual(t.cached);
  await restartLists(t.client, pending);
  expect(t.calls).toEqual([0]);
  expect(t.client.getQueryData(t.queryKey)).toEqual({ pages: [0], pageParams: [0] });
  t.close();
});

it("rechecks fresh grants and replaces restricted cursors only on a change", async () => {
  const t = list(8, false, "chat-messages");
  const queryKey = ["spaces", "fixture"];
  let membership = ["first"];
  let calls = 0;
  t.client.setQueryData(queryKey, membership);
  const observer = new QueryObserver(t.client, { queryKey, queryFn: async () => {
    calls++;
    return [...membership];
  } });
  const off = observer.subscribe(() => {});
  await refreshForeground(t.client);
  expect(t.calls).toEqual([]);
  membership = [];
  await refreshForeground(t.client);
  expect(calls).toBe(2);
  expect(t.calls).toEqual([0]);
  off();
  t.close();
});

it("clears calendar history on resume even without a separate space or permission query", async () => {
  const t = list(8, false, "life-calendar");
  const queryKey = ["life-calendar", "fixture", "month", "2028-02"];
  t.client.setQueryData(queryKey, { "2028-02-01": { total: 8 } });
  let monthCalls = 0;
  const observer = new QueryObserver(t.client, {
    queryKey,
    queryFn: async () => { monthCalls++; return {}; },
  });
  const off = observer.subscribe(() => {});
  const refreshing = refreshForeground(t.client);
  expect(t.client.getQueryData(t.queryKey)).toBeUndefined();
  expect(t.client.getQueryData(queryKey)).toBeUndefined();
  expect(await refreshing).toEqual([]);
  expect(monthCalls).toBe(1);
  expect(t.calls).toEqual([0]);
  expect(t.client.getQueryData(t.queryKey)).toEqual({ pages: [0], pageParams: [0] });
  off();
  t.close();
});
