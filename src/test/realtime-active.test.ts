import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { onRealtimeJoin, useRealtimeActive } from "../lib/realtime-active";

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

it("reconciles a resumed channel once, retries on reconnect, ignores stale join callbacks", () => {
  const refresh = vi.fn();
  const fresh = onRealtimeJoin(false, refresh);
  fresh.status("SUBSCRIBED");
  expect(refresh).not.toHaveBeenCalled();
  fresh.status("SUBSCRIBED");
  fresh.dispose();
  expect(refresh).toHaveBeenCalledTimes(1);
  const resumed = onRealtimeJoin(true, refresh);
  resumed.status("SUBSCRIBED");
  vi.advanceTimersByTime(2_000);
  expect(refresh).toHaveBeenCalledTimes(2);
  resumed.dispose();
  resumed.status("SUBSCRIBED");
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("restores state over HTTP when rejoin is slow and cancels on unmount", () => {
  const refresh = vi.fn();
  const retry = onRealtimeJoin(true, refresh);
  retry.status("CHANNEL_ERROR");
  vi.advanceTimersByTime(1200);
  expect(refresh).toHaveBeenCalledTimes(1);
  retry.status("SUBSCRIBED");
  retry.dispose();
  onRealtimeJoin(true, refresh).dispose();
  vi.advanceTimersByTime(1300);
  expect(refresh).toHaveBeenCalledTimes(2);
});
