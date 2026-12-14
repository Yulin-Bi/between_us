import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { requireClient } from "../../lib/api";
import { forOwner } from "../../lib/session-boundary";
import { supabase } from "../../lib/client";

// Infinite queries replay every loaded cursor on invalidation. Check only the
// space revision and the next deadline unless the underlying data changed.
export function useAgendaClock(
  user: string | null,
  space: string,
  family: "topics" | "agreements",
  clock: string | null | undefined,
) {
  const client = useQueryClient();
  useEffect(() => {
    if (!user || !space || !clock || !supabase) return;
    const db = requireClient();
    const queryKey =
      family === "topics"
        ? ["negotiation", "list", user, space]
        : ["agreements-page", user, space];
    let disposed = false;
    let running = false;
    let queued = false;
    let timer: number | undefined;
    const schedule = () => {
      window.clearTimeout(timer);
      if (!disposed) timer = window.setTimeout(check, 150);
    };
    const check = async () => {
      if (disposed || document.hidden || !navigator.onLine) return;
      if (running) {
        queued = true;
        return;
      }
      running = true;
      try {
        const result = await forOwner(
          db,
          user,
          db.rpc("agenda_clock", {
            p_relationship: space,
          }),
        );
        if (disposed || result.error || result.data === clock) return;
        if (!result.data) {
          await client.resetQueries({ queryKey });
          return;
        }
        await client.invalidateQueries({ queryKey }, { cancelRefetch: false });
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
    const channel = supabase
      .channel("agenda-" + family + "-" + space)
      .on(
        "postgres_changes",
        {
          event: "*",
          schema: "public",
          table: "negotiations",
          filter: "relationship_id=eq." + space,
        },
        schedule,
      )
      .subscribe((status) => {
        if (status === "SUBSCRIBED") schedule();
      });
    const tick = window.setInterval(schedule, 60_000);
    window.addEventListener("online", schedule);
    document.addEventListener("visibilitychange", schedule);
    return () => {
      disposed = true;
      window.clearInterval(tick);
      window.clearTimeout(timer);
      window.removeEventListener("online", schedule);
      document.removeEventListener("visibilitychange", schedule);
      void supabase?.removeChannel(channel);
    };
  }, [user, space, family, clock, client]);
}
