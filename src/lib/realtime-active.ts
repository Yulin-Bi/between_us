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

// Realtime 2.34 sends SUBSCRIBED before it installs the Postgres filters.
// A new Postgres subscription can also follow a CDC restart without a new
// socket join. Always reconcile on its system acknowledgement, even if
// a slow/offline connection already triggered an HTTP fallback.
export function onRealtimeJoin(refresh: () => void, current = () => true) {
  let disposed = false;
  let fallback: number | undefined;
  const poll = () => {
    if (disposed || !current()) return;
    // Some pages have no periodic read. Keep a single slow, jittered poll
    // until Postgres actually confirms the filters, even across retries.
    fallback = window.setTimeout(poll, 30_000 + Math.random() * 30_000);
    refresh();
  };
  const wait = (initial = false) => {
    if (disposed || !current() || fallback !== undefined) return;
    // Keep the first page read prompt. A common outage can disconnect
    // hundreds of already-confirmed subscriptions at the same instant.
    const delay = initial ? 1200 : 1200 + Math.round(Math.random() * 4000);
    fallback = window.setTimeout(poll, delay);
  };
  wait(true);
  return {
    status(status: string) {
      // A delayed SUBSCRIBED after the HTTP fallback still belongs to the
      // same gap. Only a new gap can arm a fresh fallback.
      if (status) wait();
    },
    system(payload: { extension: string; status: string }) {
      if (disposed || !current() || payload.extension !== "postgres_changes")
        return;
      if (payload.status !== "ok") {
        wait();
        return;
      }
      window.clearTimeout(fallback);
      fallback = undefined;
      refresh();
    },
    dispose() {
      disposed = true;
      window.clearTimeout(fallback);
    },
  };
}
