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
vi.mock("@tanstack/react-query", async (load) => ({
  ...(await load<typeof import("@tanstack/react-query")>()),
  useInfiniteQuery: () => ({}),
  useQueryClient: () => cache,
}));
vi.mock("../app/provider", () => ({ useApp: () => ({ user: account }) }));
vi.mock("../lib/api", () => ({
  requireClient: () => ({
    rpc,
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
  setSessionOwner(null);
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
