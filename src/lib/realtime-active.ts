import { useSyncExternalStore } from "react";

// Keep the subscription across brief tab switches. Once hidden for a while,
// let the last subscriber release the socket. Never pause the auth session.
const graceMs = 30_000;
const listeners = new Set<() => void>();
let active = true;
let timer: number | undefined;

function publish(next: boolean) {
  if (active === next) return;
  active = next;
  for (const notify of listeners) notify();
}

function checkVisibility() {
  window.clearTimeout(timer);
  if (!document.hidden) publish(true);
  else {
    timer = window.setTimeout(() => {
      if (document.hidden) publish(false);
    }, graceMs);
  }
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  if (listeners.size === 1) {
    document.addEventListener("visibilitychange", checkVisibility);
    window.addEventListener("pageshow", checkVisibility);
    checkVisibility();
  }
  return () => {
    listeners.delete(notify);
    if (listeners.size === 0) {
      document.removeEventListener("visibilitychange", checkVisibility);
      window.removeEventListener("pageshow", checkVisibility);
      window.clearTimeout(timer);
      active = true;
    }
  };
}

const snapshot = () => active;
export function useRealtimeActive() {
  return useSyncExternalStore(subscribe, snapshot, () => false);
}

// Reconcile events missed while paused once the server confirms the join.
// Fall back to HTTP if the socket is unavailable. A subsequent successful
// reconnect must still cover events missed after that fallback.
export function onRealtimeJoin(resumed: boolean, refresh: () => void) {
  let joined = false;
  let disposed = false;
  const fallback = resumed ? window.setTimeout(refresh, 1200) : undefined;
  return {
    status(status: string) {
      if (disposed || status !== "SUBSCRIBED") return;
      window.clearTimeout(fallback);
      if (resumed || joined) refresh();
      joined = true;
    },
    dispose() {
      disposed = true;
      window.clearTimeout(fallback);
    },
  };
}
