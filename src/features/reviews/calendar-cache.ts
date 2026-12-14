import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import type { CalendarEvent, CalendarPage } from "./service";

// Month markers and day pages share an invalidation prefix, but only day
// pages contain mutable records. Keep cursors unchanged until the next read.
export function updateCalendarEvents(
  client: QueryClient,
  user: string | null,
  change: (event: CalendarEvent) => CalendarEvent | null,
) {
  client.setQueriesData<InfiniteData<CalendarPage>>(
    { queryKey: ["life-calendar", user, "day"] },
    (old) => old && ({
      ...old,
      pages: old.pages.map((page) => ({
        ...page,
        items: page.items.flatMap((event) => change(event) ?? []),
      })),
    }),
  );
}
