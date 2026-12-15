import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { watchConnection } from "../lib/connection-recovery";

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "window",
    Object.assign(new EventTarget(), { setTimeout, clearTimeout }),
  );
  vi.stubGlobal(
    "document",
    Object.assign(new EventTarget(), { hidden: false }),
  );
  vi.stubGlobal("navigator", { onLine: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function network(onLine: boolean) {
  Object.assign(navigator, { onLine });
  window.dispatchEvent(new Event(onLine ? "online" : "offline"));
}

function visibility(hidden: boolean) {
  Object.assign(document, { hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}

function restore() {
  window.dispatchEvent(
    Object.assign(new Event("pageshow"), { persisted: true }),
  );
}

it("waits for stable connectivity and cancels pending work on disconnect or unmount", () => {
  const refresh = vi.fn();
  const banner = vi.fn();
  const sync = watchConnection(refresh, banner);
  for (let i = 0; i < 10; i++) {
    network(false);
    expect(banner).toHaveBeenLastCalledWith(false);
    network(true);
    vi.advanceTimersByTime(100);
  }
  vi.advanceTimersByTime(249);
  expect(refresh).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(refresh).toHaveBeenCalledExactlyOnceWith(true);
  network(true);
  vi.advanceTimersByTime(300);
  network(false);
  vi.advanceTimersByTime(1000);
  network(true);
  sync.dispose();
  network(true);
  restore();
  sync.appState(true);
  vi.advanceTimersByTime(1000);
  expect(refresh).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});

it("keeps a hidden reconnect pending across native, browser and back-cache resume events", () => {
  const refresh = vi.fn();
  const sync = watchConnection(refresh, vi.fn());
  visibility(false);
  expect(refresh).toHaveBeenCalledExactlyOnceWith(false);
  visibility(true);
  network(false);
  network(true);
  vi.advanceTimersByTime(500);
  expect(refresh).toHaveBeenCalledOnce();
  visibility(false);
  vi.advanceTimersByTime(250);
  sync.appState(false);
  restore();
  vi.advanceTimersByTime(500);
  expect(refresh).toHaveBeenCalledOnce();
  sync.appState(true);
  restore();
  visibility(false);
  vi.advanceTimersByTime(350);
  expect(refresh.mock.calls).toEqual([[false], [true]]);
  restore();
  vi.advanceTimersByTime(14999);
  visibility(false);
  expect(refresh).toHaveBeenCalledTimes(2);
  vi.advanceTimersByTime(1);
  restore();
  expect(refresh.mock.calls).toEqual([[false], [true], [false]]);
  sync.dispose();
});
