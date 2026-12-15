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
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function fixture() {
  const channels: Channel[] = [];
  class Channel {
    teardown = vi.fn();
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
  vi.advanceTimersByTime(450);
  expect(channel.mock.calls[1][0]).not.toBe(channel.mock.calls[0][0]);
  channels[0].change();
  channels[0].system(ready);
  expect(b).toHaveBeenCalledOnce();
  three();
  expect(removeChannel).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

it("skips transient pages, leaves immediately and reconciles the final page", () => {
  const { db, channels, removeChannel } = fixture();
  vi.spyOn(Math, "random").mockReturnValue(0);
  const read = vi.fn();
  const first = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(150);
  first();
  expect(removeChannel).toHaveBeenCalledOnce();
  const transient = watchPostgres(db, "A", [{ table: "notes" }], read);
  vi.advanceTimersByTime(170);
  transient();
  const last = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(249);
  expect(channels).toHaveLength(1);
  vi.advanceTimersByTime(1);
  expect(channels).toHaveLength(2);
  channels[0].change();
  channels[1].system(ready);
  expect(read).toHaveBeenCalledOnce();
  last();
  expect(vi.getTimerCount()).toBe(0);
});

it("bounds repeated deferrals well before the SDK idle socket timeout", () => {
  const { db, channels } = fixture();
  vi.spyOn(Math, "random").mockReturnValue(0);
  for (let i = 0; i < 10; ++i) {
    const stop = watchPostgres(db, "A", filters, vi.fn());
    vi.advanceTimersByTime(100);
    stop();
  }
  expect(channels).toHaveLength(2);
  expect(vi.getTimerCount()).toBe(0);
});

it("leaves socket errors to the SDK and polls slowly until Postgres confirms", () => {
  const { db, channels } = fixture();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  const read = vi.fn();
  const stop = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(200);
  const ch = channels[0];
  ch.status("CHANNEL_ERROR");
  ch.status("TIMED_OUT");
  vi.advanceTimersByTime(1000);
  expect(read).toHaveBeenCalledOnce();
  ch.status("SUBSCRIBED");
  ch.system({ ...ready, status: "error" });
  vi.advanceTimersByTime(44_999);
  expect(read).toHaveBeenCalledOnce();
  vi.advanceTimersByTime(1);
  expect(read).toHaveBeenCalledTimes(2);
  vi.advanceTimersByTime(45_000);
  expect(read).toHaveBeenCalledTimes(3);
  expect(channels).toHaveLength(1);
  ch.system(ready);
  expect(read).toHaveBeenCalledTimes(4);
  vi.advanceTimersByTime(120_000);
  expect(read).toHaveBeenCalledTimes(4);
  ch.system({ ...ready, status: "error" });
  vi.advanceTimersByTime(3200);
  expect(read).toHaveBeenCalledTimes(5);
  stop();
  expect(vi.getTimerCount()).toBe(0);
});

it.each([
  [0, 1200],
  [0.5, 3200],
  [0.99999, 5200],
])("spreads only the post-confirmation fallback (random %s, delay %i)", (random, delay) => {
  const { db, channels } = fixture();
  vi.spyOn(Math, "random").mockReturnValue(random);
  const read = vi.fn();
  const stop = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(1199);
  expect(read).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(read).toHaveBeenCalledOnce();
  const ch = channels[0];
  ch.system(ready);
  expect(read).toHaveBeenCalledTimes(2);
  ch.status("CHANNEL_ERROR");
  vi.advanceTimersByTime(delay - 1);
  ch.status("SUBSCRIBED");
  expect(read).toHaveBeenCalledTimes(2);
  vi.advanceTimersByTime(1);
  expect(read).toHaveBeenCalledTimes(3);
  ch.system(ready);
  expect(read).toHaveBeenCalledTimes(4);
  expect(vi.getTimerCount()).toBe(0);
  stop();
});

it("replaces only the closed channel with backoff and ignores old callbacks", () => {
  const { db, channels, removeChannel } = fixture();
  vi.spyOn(Math, "random").mockReturnValue(0);
  const read = vi.fn();
  const stop = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(0);
  channels[0].system(ready);
  for (let i = 0; i < 10; ++i) channels[0].status("CLOSED");
  expect(channels[0].teardown).toHaveBeenCalledOnce();
  vi.advanceTimersByTime(1999);
  expect(channels).toHaveLength(1);
  expect(read).toHaveBeenCalledTimes(2); // Initial ACK and short fallback.
  vi.advanceTimersByTime(1);
  expect(channels).toHaveLength(2);
  channels[0].system(ready);
  channels[0].change();
  channels[0].status("CLOSED");
  expect(read).toHaveBeenCalledTimes(2);
  channels[1].system(ready);
  channels[1].change();
  expect(read).toHaveBeenCalledTimes(4);
  channels[1].status("CLOSED");
  vi.advanceTimersByTime(3999);
  expect(channels).toHaveLength(2);
  vi.advanceTimersByTime(1);
  expect(channels).toHaveLength(3);
  channels[2].system(ready);
  vi.advanceTimersByTime(60_000);
  channels[2].status("CLOSED");
  vi.advanceTimersByTime(2000);
  expect(channels).toHaveLength(4);
  removeChannel.mockImplementationOnce(() => channels[3].status("CLOSED"));
  stop();
  channels[3].status("CLOSED");
  expect(removeChannel).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

it("never revives a pending subscription on unmount or account change", () => {
  const { db, channels } = fixture();
  const read = vi.fn();
  const stop = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(200);
  channels[0].status("CLOSED");
  stop();
  expect(vi.getTimerCount()).toBe(0);
  const old = watchPostgres(db, "A", filters, read);
  vi.advanceTimersByTime(450);
  channels[1].status("CLOSED");
  setSessionOwner("B");
  setSessionOwner("A");
  vi.advanceTimersByTime(120_000);
  expect(channels).toHaveLength(2);
  expect(read).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
  old();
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
