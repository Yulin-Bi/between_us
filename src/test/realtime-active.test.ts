import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { onRealtimeJoin, useRealtimeActive } from "../lib/realtime-active";
import { minutePoll, reconnectAfterMs } from "../lib/realtime-timing";

const store = vi.hoisted(() => ({
  subscribe: vi.fn<(listener: () => void) => () => void>(),
  snapshot: () => true,
}));
vi.mock("react", () => ({
  useSyncExternalStore: (subscribe: typeof store.subscribe, snapshot: typeof store.snapshot) => {
    Object.assign(store, { subscribe, snapshot });
    return snapshot();
  },
}));

let hidden = false;
beforeEach(() => {
  vi.useFakeTimers();
  hidden = false;
  const doc = new EventTarget();
  Object.defineProperty(doc, "hidden", { get: () => hidden });
  vi.stubGlobal("document", doc);
  vi.stubGlobal("window", Object.assign(new EventTarget(), { setTimeout, clearTimeout }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function change(value: boolean) {
  hidden = value;
  document.dispatchEvent(new Event("visibilitychange"));
}

it("keeps brief tab switches connected, pauses all consumers and resumes on visibility", () => {
  expect(useRealtimeActive()).toBe(true);
  const a = vi.fn(), b = vi.fn();
  const first = store.subscribe(a);
  const second = store.subscribe(b);
  try {
    change(true);
    vi.advanceTimersByTime(29_999);
    change(false);
    vi.advanceTimersByTime(1);
    expect(a).not.toHaveBeenCalled();
    change(true);
    vi.advanceTimersByTime(30_000);
    expect(store.snapshot()).toBe(false);
    expect(a).toHaveBeenCalledTimes(1);
    first();
    change(false);
    expect(store.snapshot()).toBe(true);
    expect(b).toHaveBeenCalledTimes(2);
    expect(a).toHaveBeenCalledTimes(1);
    change(true);
  } finally {
    first();
    second();
  }
  expect(vi.getTimerCount()).toBe(0);
});

const ready = { extension: "postgres_changes", status: "ok" };

it("waits for Postgres on first join, reconnect and CDC-only restart", () => {
  const refresh = vi.fn();
  const fresh = onRealtimeJoin(refresh);
  fresh.status("SUBSCRIBED");
  fresh.system({ extension: "system", status: "ok" });
  fresh.system({ extension: "postgres_changes", status: "error" });
  expect(refresh).not.toHaveBeenCalled();
  fresh.system(ready);
  vi.advanceTimersByTime(2_000);
  expect(refresh).toHaveBeenCalledTimes(1);
  fresh.status("CHANNEL_ERROR");
  fresh.status("SUBSCRIBED");
  fresh.system(ready);
  vi.advanceTimersByTime(2_000);
  expect(refresh).toHaveBeenCalledTimes(2);
  fresh.system(ready);
  fresh.dispose();
  fresh.status("SUBSCRIBED");
  fresh.system(ready);
  expect(refresh).toHaveBeenCalledTimes(3);
  expect(vi.getTimerCount()).toBe(0);
});

it("restores state over HTTP when rejoin is slow and cancels on unmount", () => {
  const refresh = vi.fn();
  const retry = onRealtimeJoin(refresh);
  retry.status("CHANNEL_ERROR");
  vi.advanceTimersByTime(1200);
  expect(refresh).toHaveBeenCalledTimes(1);
  retry.status("SUBSCRIBED");
  vi.advanceTimersByTime(2_000);
  expect(refresh).toHaveBeenCalledTimes(1);
  retry.system(ready);
  retry.dispose();
  onRealtimeJoin(refresh).dispose();
  vi.advanceTimersByTime(1300);
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("spreads socket retries and only the first periodic foreground refresh", () => {
  const random = vi.spyOn(Math, "random").mockReturnValue(0);
  const early = minutePoll();
  const retries = () => [1, 2, 3, 4, 50].map(reconnectAfterMs);
  expect(retries()).toEqual([750, 1500, 3750, 5000, 5000]);
  random.mockReturnValue(0.9);
  const late = minutePoll();
  expect([early(), late()]).toEqual([45_000, 58_500]);
  expect(reconnectAfterMs(1)).toBe(5250);
  random.mockReturnValue(1 - Number.EPSILON);
  expect(retries()).toEqual([5750, 6500, 8750, 10_000, 10_000]);
  vi.advanceTimersByTime(60_000);
  expect([early(), late()]).toEqual([60_000, 60_000]);
});
