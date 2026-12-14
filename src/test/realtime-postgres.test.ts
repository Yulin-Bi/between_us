import { InfiniteQueryObserver, QueryClient, QueryObserver } from "@tanstack/react-query";
import type { SupabaseClient } from "@supabase/supabase-js";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { watchPostgres, watchRealtimeQueries } from "../lib/realtime-postgres";
import { setSessionOwner } from "../lib/session-boundary";

const filters = [{ table: "relationship_members" }];
const ready = { extension: "postgres_changes", status: "ok" };
const key = ["spaces", "A"];
const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "window",
    Object.assign(new EventTarget(), { setTimeout, clearTimeout }),
  );
  setSessionOwner("A");
});
afterEach(() => {
  client.clear();
  setSessionOwner(null);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function fixture() {
  const channels: Channel[] = [];
  class Channel {
    change = () => {};
    system: (payload: typeof ready) => void = () => {};
    status: (status: string) => void = () => {};
    on(type: string, _filter: unknown, callback: () => void) {
      if (type === "system") this.system = callback;
      else this.change = callback;
      return this;
    }
    subscribe(callback: typeof this.status) {
      this.status = callback;
      this.status("SUBSCRIBED");
    }
  }
  const channel = vi.fn((name: string) => {
    expect(name).toBeTruthy();
    const next = new Channel();
    channels.push(next);
    return next;
  });
  const removeChannel = vi.fn();
  const db = { channel, removeChannel } as unknown as SupabaseClient;
  return { db, channels, channel, removeChannel };
}

it("shares filters until the last view leaves and never reuses a leaving channel", () => {
  const { db, channels, channel, removeChannel } = fixture();
  const a = vi.fn(),
    b = vi.fn();
  watchPostgres(db, "A", filters, a)();
  const one = watchPostgres(db, "A", filters, a);
  const two = watchPostgres(db, "A", filters, b);
  vi.advanceTimersByTime(200);
  expect(channels).toHaveLength(1);
  one();
  channels[0].system(ready);
  expect(a).not.toHaveBeenCalled();
  expect(b).toHaveBeenCalledOnce();
  expect(removeChannel).not.toHaveBeenCalled();
  two();
  const three = watchPostgres(db, "A", filters, b);
  vi.advanceTimersByTime(200);
  expect(channel.mock.calls[1][0]).not.toBe(channel.mock.calls[0][0]);
  channels[0].change();
  channels[0].system(ready);
  expect(b).toHaveBeenCalledOnce();
  three();
  expect(removeChannel).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

it("covers a missed write while the initial request is in flight and coalesces bursts", async () => {
  const { db, channels } = fixture();
  let finish!: (value: string) => void;
  const queryFn = vi
    .fn(async () => "new")
    .mockImplementationOnce(
      () =>
        new Promise<string>((resolve) => {
          finish = resolve;
        }),
    );
  const off = new QueryObserver(client, { queryKey: key, queryFn }).subscribe(
    () => {},
  );
  const stop = watchRealtimeQueries(db, client, "A", filters, [key]);
  const second = watchRealtimeQueries(db, client, "A", filters, [key]);
  await vi.advanceTimersByTimeAsync(300);
  expect(queryFn).toHaveBeenCalledOnce();
  channels[0].system(ready);
  await vi.advanceTimersByTimeAsync(300);
  expect(queryFn).toHaveBeenCalledOnce();
  finish("old");
  await vi.advanceTimersByTimeAsync(1);
  expect(queryFn).toHaveBeenCalledTimes(2);
  expect(client.getQueryData(key)).toBe("new");
  for (let i = 0; i < 20; ++i) channels[0].change();
  await vi.advanceTimersByTimeAsync(500);
  expect(queryFn).toHaveBeenCalledTimes(3);
  channels[0].change();
  await client.invalidateQueries({ queryKey: key });
  await vi.advanceTimersByTimeAsync(500);
  expect(queryFn).toHaveBeenCalledTimes(4);
  stop();
  second();
  off();
});

it("drops queued and late work after logout even when the same user signs back in", async () => {
  const { db, channels } = fixture();
  const queryFn = vi.fn(async () => "value");
  const off = new QueryObserver(client, { queryKey: key, queryFn }).subscribe(
    () => {},
  );
  const watch = () =>
    watchRealtimeQueries(db, client, "A", filters, [key], {
      refreshOnOnline: true,
    });
  const old = watch();
  await vi.advanceTimersByTimeAsync(200);
  channels[0].change();
  setSessionOwner(null);
  setSessionOwner("B");
  setSessionOwner("A");
  channels[0].system(ready);
  await vi.advanceTimersByTimeAsync(300);
  expect(queryFn).toHaveBeenCalledOnce();
  const next = watch();
  old();
  channels[0].system(ready);
  await vi.advanceTimersByTimeAsync(500);
  expect(queryFn).toHaveBeenCalledOnce();
  channels[1].system(ready);
  await vi.advanceTimersByTimeAsync(300);
  expect(queryFn).toHaveBeenCalledTimes(2);
  window.dispatchEvent(new Event("online"));
  next();
  await vi.advanceTimersByTimeAsync(2_000);
  expect(queryFn).toHaveBeenCalledTimes(2);
  off();
});

it("coalesces overlapping channels and never refreshes a different account", async () => {
  const { db, channels } = fixture();
  const read = vi.fn(async () => "A");
  const other = vi.fn(async () => "B");
  const off = new QueryObserver(client, {
    queryKey: key,
    queryFn: read,
  }).subscribe(() => {});
  const offOther = new QueryObserver(client, {
    queryKey: ["spaces", "B"],
    queryFn: other,
  }).subscribe(() => {});
  const stop = watchRealtimeQueries(db, client, "A", filters, [key]);
  const stopCards = watchRealtimeQueries(
    db,
    client,
    "A",
    [{ table: "relationship_wish_cards", filter: "relationship_id=eq.test" }],
    [key],
  );
  await vi.advanceTimersByTimeAsync(200);
  expect(channels).toHaveLength(2);
  for (const channel of channels) channel.system(ready);
  await vi.advanceTimersByTimeAsync(300);
  expect(read).toHaveBeenCalledTimes(2);
  expect(other).toHaveBeenCalledOnce();
  stop();
  stopCards();
  off();
  offOther();
});

it("reconciles a late acknowledgement even after a fallback and a failed newer fetch", async () => {
  const { db, channels } = fixture();
  const read = vi.fn(async () => "initial");
  const off = new QueryObserver(client, { queryKey: key, queryFn: read }).subscribe(() => {});
  const stop = watchRealtimeQueries(db, client, "A", filters, [key]);
  await vi.advanceTimersByTimeAsync(1500);
  expect(read).toHaveBeenCalledTimes(2);
  channels[0].system(ready);
  read.mockRejectedValueOnce(Error("offline")).mockResolvedValueOnce("corrected");
  await client.refetchQueries({ queryKey: key });
  await vi.advanceTimersByTimeAsync(500);
  expect(read).toHaveBeenCalledTimes(4);
  expect(client.getQueryData(key)).toBe("corrected");
  stop();
  off();
});

it("does not mistake an overlapping next page or optimistic update for a full refresh", async () => {
  const { db, channels } = fixture();
  const calls: number[] = [];
  let done!: () => void;
  const observer = new InfiniteQueryObserver(client, {
    queryKey: key,
    initialPageParam: 0,
    getNextPageParam: (last: number) => last + 1,
    queryFn: async ({ pageParam }) => {
      calls.push(pageParam);
      if (calls.length === 2) await new Promise<void>((resolve) => { done = resolve; });
      return pageParam;
    },
  });
  const off = observer.subscribe(() => {});
  const stop = watchRealtimeQueries(db, client, "A", filters, [key]);
  await vi.advanceTimersByTimeAsync(300);
  channels[0].system(ready);
  const next = observer.fetchNextPage();
  client.setQueryData(key, client.getQueryData(key));
  await vi.advanceTimersByTimeAsync(300);
  expect(calls).toEqual([0, 1]);
  done();
  await next;
  await vi.advanceTimersByTimeAsync(1);
  expect(calls).toEqual([0, 1, 0, 1]);
  stop();
  off();
});
