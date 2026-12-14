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
