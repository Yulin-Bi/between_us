import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { usePersonalItems } from "../features/memo/service";
import { setSessionOwner } from "../lib/session-boundary";

const account = "10000000-0000-4000-8000-000000000001";
const item = "20000000-0000-4000-8000-000000000001";
const other = "20000000-0000-4000-8000-000000000002";
const listKey = ["personal-items", account, "todo"];
const dueKey = ["due-todos", account];
const cache = new QueryClient();
const rpc = vi.fn();
const from = vi.fn();
vi.mock("@tanstack/react-query", async (load) => ({
  ...(await load<typeof import("@tanstack/react-query")>()),
  useInfiniteQuery: () => ({}),
  useQueryClient: () => cache,
}));
vi.mock("../app/provider", () => ({ useApp: () => ({ user: account }) }));
vi.mock("../lib/api", () => ({
  requireClient: () => ({
    rpc,
    from,
    auth: {
      getSession: async () => ({
        data: { session: { user: { id: account }, access_token: "A" } },
      }),
    },
  }),
}));

function pending() {
  let finish!: (value: unknown) => void;
  const request = Object.assign(
    new Promise((resolve) => {
      finish = resolve;
    }),
    { setHeader: vi.fn() },
  );
  rpc.mockReturnValueOnce(request);
  return { finish, request };
}

const todo = (id: string) => ({
  id,
  content: id,
  updated_at: "2026-01-01",
  completed_at: null,
});
beforeEach(() => {
  setSessionOwner(account);
  cache.setQueryData(dueKey, [todo(item), todo(other)]);
  cache.setQueryData(listKey, {
    pages: [{ items: [todo(item), todo(other)] }],
    pageParams: [null],
  });
});
afterEach(() => {
  cache.clear();
  rpc.mockReset();
  from.mockReset();
  setSessionOwner(null);
});

const initial = {
  ...todo(item), kind: "todo", ai_opt_in: false, repeat_rule: "weekly",
  created_at: "2026-03-31T16:00:00Z", due_at: "2026-04-07",
  content: "周末ABC_96%\\咖啡",
};

function seed(kind: string, date = "", search = "", completed = "all", owner = account, hasItem = false) {
  const key = ["personal-items", owner, kind, completed, date, search];
  const cursor = { created_at: initial.created_at, id: other };
  cache.setQueryData(key, {
    pages: [{ items: [], next: cursor }, { items: hasItem ? [initial] : [] }],
    pageParams: [null, cursor],
  });
  return () => cache.getQueryData<{ pages: { items: typeof initial[] }[] }>(key)!
    .pages.flatMap((p) => p.items.map((row) => row.id));
}

it("does not mix newly saved todos into memo, other-owner or unrelated filtered pages", async () => {
  const memo = seed("memo");
  const peer = seed("todo", "", "", "all", "B");
  const done = seed("todo", "", "", "done");
  const wrongDay = seed("todo", "2025-04-07");
  const wrongText = seed("todo", "", "abcz96");
  const matched = seed("todo", initial.due_at, "abc_96%\\", "open");
  from.mockReturnValue({ insert: () => Object.assign(Promise.resolve({}), { setHeader: vi.fn() }) });
  await usePersonalItems("all").save({
    kind: "todo", content: initial.content, due_at: initial.due_at,
  }, other);
  for (const read of [memo, peer, done, wrongDay, wrongText]) expect(read()).toEqual([]);
  expect(matched()).toEqual([other]);
});

it("filters a spawned recurrence by Beijing creation day, due date and literal search", async () => {
  const memo = seed("memo");
  const wrongDate = seed("todo", "2026-03-31");
  const wrongText = seed("todo", "", "ABC_96%X");
  const due = seed("todo", initial.due_at, "咖啡");
  const created = seed("todo", "2026-04-01", "abc_96%\\");
  const { finish } = pending();
  const toggled = usePersonalItems("todo").toggleCompleted(item, null);
  finish({ data: { item: { ...initial, completed_at: initial.created_at }, spawned: { ...initial, id: other } } });
  await toggled;
  for (const read of [memo, wrongDate, wrongText]) expect(read()).not.toContain(other);
  for (const read of [due, created]) expect(read()).toEqual([other]);
});

it("removes edited items from old matches without moving later-page entries or changing another owner", async () => {
  const oldWord = seed("todo", "", "咖啡", "all", account, true);
  const oldDay = seed("todo", initial.due_at, "", "all", account, true);
  const sameDay = seed("todo", "2026-04-01", "", "all", account, true);
  const peer = seed("todo", "", "咖啡", "all", "B", true);
  const write = {
    update: vi.fn().mockReturnThis(), eq: vi.fn().mockReturnThis(), select: vi.fn().mockReturnThis(),
    maybeSingle: () => Object.assign(Promise.resolve({ data: { id: item } }), { setHeader: vi.fn() }),
  };
  from.mockReturnValue(write);
  await usePersonalItems("all").save({ kind: "todo", content: "绿茶", due_at: null }, item, initial.updated_at);
  expect(oldWord()).toEqual([]);
  expect(oldDay()).toEqual([]);
  expect(sameDay()).toEqual([item]);
  expect(peer()).toEqual([item]);
  expect(cache.getQueryData([...listKey, "all", "2026-04-01", ""])).toMatchObject({
    pages: [{ items: [], next: { id: other } }, { items: [{ id: item, content: "绿茶" }] }],
    pageParams: [null, { id: other }],
  });
  await usePersonalItems("all").save({ kind: "memo", content: "绿茶", due_at: null }, item, initial.updated_at);
  expect(sameDay()).toEqual([]);
});

it("never dispatches a queued action after logout and return to the same account", async () => {
  const { toggleCompleted } = usePersonalItems("todo");
  const { finish, request } = pending();
  const first = toggleCompleted(item, null);
  const second = toggleCompleted(item, "2026-01-02");
  await vi.waitFor(() =>
    expect(request.setHeader).toHaveBeenCalledWith(
      "x-expected-user-id",
      account,
    ),
  );
  setSessionOwner(null);
  cache.clear();
  setSessionOwner(account);
  finish({ error: { message: "failed" } });
  const results = await Promise.allSettled([first, second]);
  expect(results.map((r) => r.status)).toEqual(["rejected", "rejected"]);
  expect(rpc).toHaveBeenCalledOnce();
  expect(cache.getQueryData(listKey)).toBeUndefined();
  expect(cache.getQueryData(dueKey)).toBeUndefined();
});

it("keeps a pending reminder and rolls back only its checkbox on failure", async () => {
  const { toggleCompleted } = usePersonalItems("todo");
  const { finish } = pending();
  const first = toggleCompleted(item, null);
  await vi.waitFor(() => expect(rpc).toHaveBeenCalledOnce());
  expect(cache.getQueryData(dueKey)).toEqual([todo(item), todo(other)]);
  const fresh = { ...todo(other), content: "new content" };
  cache.setQueryData(dueKey, [todo(item), fresh]);
  const page = cache.getQueryData<{ pages: { items: unknown[] }[] }>(listKey)!;
  cache.setQueryData(listKey, {
    ...page,
    pages: [{ items: [page.pages[0].items[0], fresh] }],
  });
  finish({ error: { message: "failed" } });
  await expect(first).rejects.toThrow("更新失败");
  expect(cache.getQueryData(dueKey)).toEqual([todo(item), fresh]);
  expect(cache.getQueryData(listKey)).toMatchObject({
    pages: [{ items: [todo(item), fresh] }],
  });
});

it.each([false, true])("updates just the matching day todo and invalidates new occurrences (spawned %s)", async (spawn) => {
  const dayKey = ["life-calendar", account, "day", "2026-01-01"];
  const otherKey = ["life-calendar", "other", "day", "2026-01-01"];
  const monthKey = ["life-calendar", account, "month", "2026-01"];
  const month = { "2026-01-01": { total: 2, kinds: ["todo", "emotion"] } };
  const note = { id: item, kind: "emotion", title: "note", detail: null, completed_at: null };
  const event = { ...note, kind: "todo", title: "todo" };
  const cursor = { id: item, kind: "todo" };
  const day = {
    pages: [{ items: [event], next: cursor }, { items: [note], next: null }],
    pageParams: [null, cursor],
  };
  cache.setQueryData(monthKey, month);
  cache.setQueryData(dayKey, day);
  cache.setQueryData(otherKey, day);
  const { finish } = pending();
  const toggled = usePersonalItems("todo").toggleCompleted(item, null);
  const record = {
    ...todo(item), kind: "todo", ai_opt_in: false,
    created_at: "2026-01-01", due_at: "2026-01-01", completed_at: "2026-01-01",
  };
  finish({ data: {
    item: record, spawned: spawn ? { ...record, id: other, completed_at: null } : null,
  } });
  await toggled;
  expect(cache.getQueryData(dayKey)).toEqual({
    ...day,
    pages: [
      { items: [{ ...event, completed_at: record.completed_at }], next: cursor },
      day.pages[1],
    ],
  });
  expect(cache.getQueryData(otherKey)).toEqual(day);
  expect(cache.getQueryData(monthKey)).toEqual(month);
  expect(cache.getQueryState(monthKey)?.isInvalidated).toBe(spawn);
  expect(cache.getQueryState(otherKey)?.isInvalidated).toBe(false);
});
