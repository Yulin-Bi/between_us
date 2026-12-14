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
// socket join. Always reconcile on its system acknowledgement, even if a
// slow/offline connection already triggered the one-shot HTTP fallback.
export function onRealtimeJoin(refresh: () => void) {
  let disposed = false;
  let ready = false;
  let fallback: number | undefined;
  const wait = () => {
    if (disposed || fallback !== undefined) return;
    ready = false;
    fallback = window.setTimeout(() => {
      fallback = undefined;
      if (!disposed) refresh();
    }, 1200);
  };
  wait();
  return {
    status(status: string) {
      // A delayed SUBSCRIBED after the HTTP fallback still belongs to the
      // same gap. Only a new gap can arm a fresh fallback.
      if (ready && status) wait();
    },
    system(payload: { extension: string; status: string }) {
      if (disposed || payload.extension !== "postgres_changes") return;
      if (payload.status !== "ok") {
        if (ready) wait();
        return;
      }
      window.clearTimeout(fallback);
      fallback = undefined;
      ready = true;
      refresh();
    },
    dispose() {
      disposed = true;
      window.clearTimeout(fallback);
    },
  };
}
