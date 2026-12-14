import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { requireClient } from "../../lib/api";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { supabase } from "../../lib/client";
import { useRealtimeActive } from "../../lib/realtime-active";
import { watchPostgres } from "../../lib/realtime-postgres";

// Infinite queries replay every loaded cursor on invalidation. Check only the
// space revision and the next deadline unless the underlying data changed.
export function useAgendaClock(
  user: string | null,
  space: string,
  family: "topics" | "agreements" | "home",
  clock: string | null | undefined,
) {
  const client = useQueryClient();
  const active = useRealtimeActive();
  const revision = useRef(clock);
  // Home has a dedicated initial read. Join alongside membership while it is
  // pending, so their post-join reads can share the same home snapshot.
  const ready = !!clock || (family === "home" && clock === undefined);
  // Keep the existing channel when a write advances this space's revision.
  useEffect(() => {
    revision.current = clock;
  }, [clock]);
  useEffect(() => {
    if (!active || !user || !space || !ready || !supabase) return;
    const db = requireClient();
    const current = sessionGuard(user);
    const queryKey =
      family === "topics"
        ? ["negotiation", "list", user, space]
        : ["agreements-page", user, space];
    let disposed = false;
    let running = false;
    let queued = false;
    let timer: number | undefined;
    const homeKey = ["space-summary", user, "home", space];
    const cache = client.getQueryCache();
    let coveringRead: Promise<boolean> | undefined;
    const unwatch =
      family === "home" &&
      cache.subscribe((event) => {
        if (
          timer === undefined ||
          event.type !== "updated" ||
          event.action.type !== "fetch" ||
          event.query !== cache.find({ queryKey: homeKey })
        )
          return;
        // Query emits "fetch" just before it publishes the request promise.
        // A canceled/failed read or an inaccessible home still needs the check.
        coveringRead = Promise.resolve()
          .then(() => event.query.promise)
          .then(Boolean, () => false);
      });
    const schedule = () => {
      if (!disposed && current()) {
        coveringRead = undefined;
        timer ??= window.setTimeout(
          check,
          (family === "home" ? 300 : 150) + Math.random() * 150,
        );
      }
    };
    const check = async () => {
      timer = undefined;
      if (disposed || !current() || document.hidden || !navigator.onLine)
        return;
      if (running) {
        queued = true;
        return;
      }
      running = true;
      try {
        if (coveringRead && (await coveringRead)) return;
        if (disposed || !current()) return;
        const result = await forOwner(
          db,
          user,
          db.rpc("agenda_clock", {
            p_relationship: space,
          }),
        );
        if (
          disposed ||
          !current() ||
          result.error ||
          result.data === revision.current
        )
          return;
        if (!result.data) {
          await Promise.all([
            client.resetQueries({ queryKey }),
            client.resetQueries({ queryKey: homeKey }),
            client.invalidateQueries({ queryKey: ["spaces", user] }),
          ]);
          return;
        }
        if (client.isFetching({ queryKey })) queued = true;
        await client.invalidateQueries({ queryKey }, { cancelRefetch: false });
        if (disposed || !current()) return;
        void client.invalidateQueries({ queryKey: ["space-summary", user] });
      } catch {
        // A disconnected session is checked again on reconnect.
      } finally {
        running = false;
        if (queued) {
          queued = false;
          schedule();
        }
      }
    };
    const filter = "relationship_id=eq." + space;
    const filters = [{ table: "negotiations", filter }];
    if (family !== "topics") {
      filters.push({ table: "lightweight_agreements", filter });
    }
    const stop = watchPostgres(supabase, user, filters, schedule);
    // The home query already receives the clock with its periodic badge refresh.
    const tick =
      family === "home" ? undefined : window.setInterval(schedule, 60_000);
    window.addEventListener("online", schedule);
    document.addEventListener("visibilitychange", schedule);
    return () => {
      disposed = true;
      if (unwatch) unwatch();
      window.clearInterval(tick);
      window.clearTimeout(timer);
      window.removeEventListener("online", schedule);
      document.removeEventListener("visibilitychange", schedule);
      stop();
    };
  }, [active, user, space, family, ready, client]);
}
