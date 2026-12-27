import { QueryClient, type InfiniteData } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { refreshChatPage, type ChatPage } from "./refresh-page";

type Row = { id: string; created_at: string; preview?: string };
type Pages = InfiniteData<ChatPage<Row, Row>, Row | undefined>;
const byId = (row: Row) => row.id;
const cursor = ({ created_at, id }: Row) => ({ created_at, id });
const rows = (start: number, count: number) =>
  Array.from({ length: count }, (_, offset) => ({
    id: String(start - offset),
    created_at: "2026-12-14T00:00:00Z",
  }));
function fixture(client: QueryClient, key: string[], n: number, size: number) {
  const pages = Array.from({ length: n }, (_, i) => {
    const items = rows(500 - i * size, size);
    return { items, nextCursor: cursor(items[items.length - 1]) };
  });
  client.setQueryData<Pages>(key, {
    pages,
    pageParams: pages.map((_, i) => pages[i - 1]?.nextCursor),
  });
  return () => client.getQueryData<Pages>(key)!;
}
it("reconciles a turn across ten message pages and four thread pages with two reads", async () => {
  const client = new QueryClient();
  const messages = ["chat-messages"],
    threads = ["chat-threads"];
  const getMessages = fixture(client, messages, 10, 20);
  const getThreads = fixture(client, threads, 4, 30);
  const loadMessages = vi.fn(async () => ({
    items: rows(502, 20),
    nextCursor: rows(483, 1)[0],
  }));
  const loadThreads = vi.fn(async () => ({
    items: rows(440, 30).map((row) =>
      row.id === "430" ? { ...row, preview: "new" } : row,
    ),
    nextCursor: rows(411, 1)[0],
  }));
  await refreshChatPage(client, messages, loadMessages, byId, cursor);
  await refreshChatPage(client, threads, loadThreads, byId, cursor, "430");
  expect(loadMessages).toHaveBeenCalledTimes(1);
  expect(loadThreads).toHaveBeenCalledTimes(1);
  expect(loadThreads).toHaveBeenCalledWith(rows(441, 1)[0]);
  expect(getMessages().pages.flatMap((p) => p.items)).toEqual(rows(502, 202));
  expect(getMessages().pages.at(-1)?.nextCursor).toEqual(rows(301, 1)[0]);
  expect(getThreads().pages[2].items[10].preview).toBe("new");
  expect(
    getThreads()
      .pages.flatMap((p) => p.items)
      .map(byId),
  ).toEqual(rows(500, 120).map(byId));
  for (const data of [getMessages(), getThreads()]) {
    expect(data.pageParams).toEqual(
      data.pages.map((_, i) => data.pages[i - 1]?.nextCursor),
    );
  }
  client.clear();
});

it("handles deletions, page overlap and a missing join without a gap", async () => {
  const client = new QueryClient(),
    key = ["chat-threads"];
  const data = fixture(client, key, 4, 3);
  await refreshChatPage(
    client,
    key,
    async () => ({ items: rows(496, 3), nextCursor: rows(494, 1)[0] }),
    byId,
    cursor,
    "497",
  );
  expect(data().pages.flatMap((p) => p.items)).toEqual([
    ...rows(500, 3),
    ...rows(496, 8),
  ]);
  await refreshChatPage(
    client,
    key,
    async () => ({ items: rows(600, 3), nextCursor: rows(598, 1)[0] }),
    byId,
    cursor,
  );
  expect(data().pages).toEqual([
    { items: rows(600, 3), nextCursor: rows(598, 1)[0] },
  ]);
  await refreshChatPage(client, key, async () => ({ items: [] }), byId, cursor);
  expect(data().pages).toEqual([{ items: [] }]);
  client.clear();
});

it("a delayed read cannot restore a cleared user cache or overwrite a later turn", async () => {
  const client = new QueryClient(),
    key = ["chat-messages"];
  const data = fixture(client, key, 1, 3);
  const pending = refreshChatPage(
    client,
    key,
    async () => ({ items: rows(505, 3) }),
    byId,
    cursor,
  );
  const latest = { pages: [{ items: rows(601, 3) }], pageParams: [undefined] };
  client.setQueryData(key, latest);
  await pending;
  expect(data()).toEqual(latest);
  const late = refreshChatPage(
    client,
    key,
    async () => ({ items: rows(602, 3) }),
    byId,
    cursor,
  );
  client.clear();
  await late;
  expect(data()).toBeUndefined();
});
