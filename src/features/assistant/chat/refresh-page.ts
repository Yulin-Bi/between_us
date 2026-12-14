import type {
  InfiniteData,
  QueryClient,
  QueryKey,
} from "@tanstack/react-query";

export type ChatPage<Row, Cursor> = { items: Row[]; nextCursor?: Cursor };
type ChatPages<Row, Cursor> = InfiniteData<
  ChatPage<Row, Cursor>,
  Cursor | undefined
>;

/**
 * Messages and threads both have immutable (created_at, id) order. Refresh the
 * affected page only, retaining a cached suffix only when the server's oldest
 * row provides a known join point. No match means there may be an unseen gap.
 */
export async function refreshChatPage<Row, Cursor>(
  client: QueryClient,
  key: QueryKey,
  load: (cursor?: Cursor) => Promise<ChatPage<Row, Cursor>>,
  id: (row: Row) => string,
  cursor: (row: Row) => Cursor,
  changedId?: string,
) {
  const previous = client.getQueryData<ChatPages<Row, Cursor>>(key);
  if (!previous?.pages.length) return;
  const index = changedId
    ? Math.max(
        0,
        previous.pages.findIndex((page) =>
          page.items.some((item) => id(item) === changedId),
        ),
      )
    : 0;
  try {
    const first = previous.pageParams[index];
    const fresh = await load(first);
    // An account change, deletion, newer turn or foreground refresh wins.
    if (client.getQueryData(key) !== previous) return;
    const pages = previous.pages.slice(0, index);
    const pageParams = previous.pageParams.slice(0, index);
    const rows = fresh.items.slice();
    const size = rows.length;
    let more = !!fresh.nextCursor;
    if (more && size) {
      const last = id(rows[size - 1]);
      const old = previous.pages.slice(index).flatMap((page) => page.items);
      const boundary = old.findIndex((item) => id(item) === last);
      if (boundary >= 0) {
        const seen = new Set(rows.map(id));
        for (const item of old.slice(boundary + 1)) {
          if (seen.has(id(item))) continue;
          seen.add(id(item));
          rows.push(item);
        }
        more =
          !!previous.pages[previous.pages.length - 1].nextCursor ||
          boundary === old.length - 1;
      }
    }
    // Rebuild cursors from the actual page boundaries, including timestamp ties.
    let next = first;
    for (let start = 0; start < rows.length; start += size) {
      const items = rows.slice(start, start + size);
      pageParams.push(next);
      next =
        start + size < rows.length || more
          ? cursor(items[items.length - 1])
          : undefined;
      pages.push({ items, nextCursor: next });
    }
    if (!size) {
      pageParams.push(first);
      pages.push(fresh);
    }
    client.setQueryData<ChatPages<Row, Cursor>>(key, { pages, pageParams });
  } catch {
    // Leave the confirmed response visible after a transient reconciliation error.
    if (client.getQueryData(key) === previous)
      await client.invalidateQueries({
        queryKey: key,
        exact: true,
        refetchType: "none",
      });
  }
}
