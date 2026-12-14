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
    const join = onRealtimeJoin(notify);
    let channel: ReturnType<Database["channel"]> | undefined;
    // Spread simultaneous foreground joins and skip short-lived mounts.
    const start = window.setTimeout(() => {
      if (!current() || !listeners.size) return;
      channel = db.channel("changes-" + ++channelId);
      for (const filter of filters) {
        channel.on(
          "postgres_changes",
          { event: "*", schema: "public", ...filter },
          notify,
        );
      }
      channel.on("system", {}, join.system).subscribe(join.status);
    }, Math.random() * 200);
    entry = {
      current,
      listeners,
      close() {
        listeners.clear();
        join.dispose();
        window.clearTimeout(start);
        if (channel) void db.removeChannel(channel);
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
