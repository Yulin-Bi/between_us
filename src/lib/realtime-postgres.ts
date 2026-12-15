import type { SupabaseClient } from "@supabase/supabase-js";
import type { Query, QueryClient, QueryKey } from "@tanstack/react-query";
import { onRealtimeJoin } from "./realtime-active";
import { sessionGuard } from "./session-boundary";

type Database = Pick<SupabaseClient, "channel" | "removeChannel">;
type Filter = { table: string; filter?: string };
type Subscription = {
  current: () => boolean;
  listeners: Set<() => void>;
  close: () => void;
};
const subscriptions = new WeakMap<Database, Map<string, Subscription>>();
const timing = new WeakMap<Database, { lastJoin: number; deferUntil: number }>();
let channelId = 0;

// Share only identical filters within the same login. Supabase returns an
// existing channel by topic, even while its asynchronous leave is pending.
export function watchPostgres(
  db: Database,
  owner: string,
  filters: Filter[],
  refresh: () => void,
) {
  const channels = subscriptions.get(db) ?? new Map<string, Subscription>();
  subscriptions.set(db, channels);
  const key = JSON.stringify([owner, filters]);
  let entry = channels.get(key);
  if (!entry?.current()) {
    entry?.close();
    const current = sessionGuard(owner);
    const listeners = new Set<() => void>();
    const notify = () => {
      if (current()) for (const listener of listeners) listener();
    };
    const join = onRealtimeJoin(notify, current);
    const clock = timing.get(db) ?? { lastJoin: 0, deferUntil: 0 };
    timing.set(db, clock);
    let channel: ReturnType<Database["channel"]> | undefined;
    let retry = 2000;
    const open = () => {
      if (!current() || !listeners.size) return;
      const next = db.channel("changes-" + ++channelId);
      channel = next;
      const started = Date.now();
      clock.lastJoin = started;
      for (const filter of filters) {
        next.on(
          "postgres_changes",
          { event: "*", schema: "public", ...filter },
          () => {
            if (channel === next) notify();
          },
        );
      }
      next
        .on("system", {}, (payload) => {
          if (channel === next) join.system(payload);
        })
        .subscribe((status) => {
          if (channel !== next) return;
          join.status(status);
          // Phoenix retries errors and timeouts itself. CLOSED removes the
          // channel entirely, so only this terminal state needs a new topic.
          if (status !== "CLOSED") return;
          channel = undefined;
          // A server close before the join reply can leave a timeout behind.
          next.teardown();
          if (!current()) return;
          // A flapping channel can acknowledge every join before closing.
          if (Date.now() - started >= 60_000) retry = 2000;
          start = window.setTimeout(open, retry * (1 + 2 * Math.random()));
          retry = Math.min(15_000, retry * 2);
        });
    };
    // After a short visit let rapid navigation settle before opening another
    // topic. Never hold the old channel open or postpone the HTTP fallback.
    const mounted = Date.now();
    const delay = Math.max(0, Math.min(250, clock.deferUntil - mounted));
    let start = window.setTimeout(open, delay + Math.random() * 200);
    entry = {
      current,
      listeners,
      close() {
        const now = Date.now();
        // Bound deferral across many quick pages so the SDK's 2 s empty
        // socket timeout doesn't force a fresh handshake every few pages.
        if (now - mounted < 400)
          clock.deferUntil = Math.min(now + 250, clock.lastJoin + 1000);
        listeners.clear();
        join.dispose();
        window.clearTimeout(start);
        const leaving = channel;
        // Unsubscribe also emits CLOSED, sometimes synchronously.
        channel = undefined;
        if (leaving) void db.removeChannel(leaving);
      },
    };
    channels.set(key, entry);
  }
  const subscription = entry;
  const listener = () => refresh();
  subscription.listeners.add(listener);
  return () => {
    if (!subscription.listeners.delete(listener) || subscription.listeners.size)
      return;
    channels.delete(key);
    subscription.close();
  };
}

// Invalidation during the initial fetch reuses its old snapshot. Wait for
// that fetch, then read once. If another full fetch started after our event
// (e.g. a mutation, foreground refresh or overlapping channel), only its
// successful response covers us. Optimistic cache changes never do.
export function watchRealtimeQueries(
  db: Database,
  client: QueryClient,
  owner: string,
  filters: Filter[],
  keys: QueryKey[],
  options?: { refreshOnOnline: boolean },
) {
  const current = sessionGuard(owner);
  const cache = client.getQueryCache();
  const pending = new Map<Query, boolean>();
  let disposed = false;
  let timer: number | undefined;
  const flush = () => {
    timer = undefined;
    if (disposed || !current()) return;
    const idle = new Set<Query>();
    for (const query of pending.keys()) {
      if (query.state.fetchStatus !== "idle") continue;
      pending.delete(query);
      idle.add(query);
    }
    if (!idle.size) return;
    void client.invalidateQueries(
      { predicate: (candidate) => idle.has(candidate) },
      { cancelRefetch: false },
    );
  };
  const unsubscribe = cache.subscribe((event) => {
    if (!pending.has(event.query)) return;
    if (event.type === "removed") pending.delete(event.query);
    if (event.type !== "updated") return;
    if (event.action.type === "fetch") {
      pending.set(event.query, !event.query.state.fetchMeta?.fetchMore);
    } else if (
      pending.get(event.query) &&
      event.action.type === "success" &&
      !event.action.manual
    ) {
      pending.delete(event.query);
    } else if (
      timer === undefined &&
      event.query.state.fetchStatus === "idle"
    ) {
      queueMicrotask(() => {
        if (timer === undefined) flush();
      });
    }
  });
  const refresh = () => {
    if (disposed || !current()) return;
    for (const queryKey of keys) {
      for (const query of cache.findAll({ queryKey })) {
        pending.set(query, false);
      }
    }
    // A fixed window also makes progress under a continuous stream of writes.
    timer ??= window.setTimeout(flush, 120 + Math.random() * 120);
  };
  const stop = watchPostgres(db, owner, filters, refresh);
  if (options?.refreshOnOnline) window.addEventListener("online", refresh);
  return () => {
    disposed = true;
    unsubscribe();
    if (options?.refreshOnOnline) window.removeEventListener("online", refresh);
    window.clearTimeout(timer);
    pending.clear();
    stop();
  };
}
