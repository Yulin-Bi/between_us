import { createForegroundThrottle } from "./native-ux";

export const reconnectDelayMs = 350;

// A radio handover can announce several short connections. Keep the pending
// check until the page is visible, even within the ordinary foreground gate.
export function watchConnection(
  refresh: (reconnected: boolean) => void,
  connectionChanged: (online: boolean) => void,
) {
  const throttle = createForegroundThrottle();
  let pending = !navigator.onLine;
  let inactive = false;
  let stopped = false;
  let timer: number | undefined;

  function cancel() {
    window.clearTimeout(timer);
    timer = undefined;
  }

  function resume() {
    if (stopped || inactive || document.hidden || !navigator.onLine) return;
    if (!pending) {
      if (throttle.shouldSync()) refresh(false);
      return;
    }
    if (timer !== undefined) return;
    timer = window.setTimeout(() => {
      timer = undefined;
      if (stopped || inactive || document.hidden || !navigator.onLine) return;
      pending = false;
      throttle.markSynced();
      refresh(true);
    }, reconnectDelayMs);
  }

  function networkChanged(event: Event) {
    cancel();
    pending = true;
    const online = event.type === "online" && navigator.onLine;
    connectionChanged(online);
    if (online) resume();
  }

  function visibilityChanged() {
    if (document.hidden) cancel();
    else resume();
  }

  function restored(event: PageTransitionEvent) {
    if (event.persisted) resume();
  }

  window.addEventListener("online", networkChanged);
  window.addEventListener("offline", networkChanged);
  window.addEventListener("pageshow", restored);
  document.addEventListener("visibilitychange", visibilityChanged);
  return {
    appState(active: boolean) {
      if (stopped) return;
      inactive = !active;
      if (inactive) cancel();
      else resume();
    },
    dispose() {
      stopped = true;
      cancel();
      window.removeEventListener("online", networkChanged);
      window.removeEventListener("offline", networkChanged);
      window.removeEventListener("pageshow", restored);
      document.removeEventListener("visibilitychange", visibilityChanged);
    },
  };
}
