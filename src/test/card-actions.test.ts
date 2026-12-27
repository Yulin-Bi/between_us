import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { useCards } from "../features/cards/service";
import { setSessionOwner } from "../lib/session-boundary";

const cache = new QueryClient();
const invoke = vi.fn();
const user = "A",
  space = "pair";
const received = ["cards", user, space, "received", ""];
const sent = ["cards", user, space, "sent", "2026-04-01"];
const card = {
  id: "invitation",
  recipient_id: user,
  kind: "invitation",
  revision: 1,
  status: "sent",
};
const inbox = {
  pages: [
    { items: [], waiting: 2 },
    { items: [card], waiting: null },
  ],
  pageParams: [undefined, "page-2"],
};
const outbox = { pages: [{ items: [], waiting: 2 }], pageParams: [undefined] };

vi.mock("react", () => ({ useEffect: () => {} }));
vi.mock("../lib/realtime-active", () => ({ useRealtimeActive: () => false }));
vi.mock("../lib/client", () => ({ supabase: null }));
vi.mock("../lib/api", () => ({
  invoke: (...args: unknown[]) => invoke(...args),
}));
vi.mock("../app/provider", () => ({ useApp: () => ({ user }) }));
vi.mock("@tanstack/react-query", async (load) => ({
  ...(await load<typeof import("@tanstack/react-query")>()),
  useInfiniteQuery: () => ({ data: cache.getQueryData(received) }),
  useQueryClient: () => cache,
}));

beforeEach(() => {
  setSessionOwner(user);
  cache.setQueryData(received, inbox);
  cache.setQueryData(sent, outbox);
});
afterEach(() => {
  cache.clear();
  invoke.mockReset();
  setSessionOwner(null);
});

it("updates the first page across tabs when answering a later invitation, then rolls back on failure", async () => {
  invoke.mockRejectedValueOnce(Error("conflict"));
  const { action, waitingCount } = useCards(space, "received");
  expect(waitingCount).toBe(2);
  const pending = action(card.id, 1, "reply", "accepted");
  expect(cache.getQueryData(received)).toMatchObject({
    pages: [{ waiting: 1 }, { waiting: null, items: [{ status: "accepted" }] }],
  });
  expect(cache.getQueryData(sent)).toMatchObject({ pages: [{ waiting: 1 }] });
  await expect(pending).rejects.toThrow("conflict");
  expect(cache.getQueryData(received)).toEqual(inbox);
  expect(cache.getQueryData(sent)).toEqual(outbox);
  expect(cache.getQueryState(received)?.isInvalidated).toBe(true);
});

it("never restores old data after a permission refresh or a same-account relogin", async () => {
  const empty = { pages: [{ items: [], waiting: 0 }], pageParams: [undefined] };
  const { action } = useCards(space, "received");
  invoke.mockRejectedValue(Error("revoked"));
  const denied = action(card.id, 1, "reply", "declined");
  cache.setQueryData(received, empty);
  await expect(denied).rejects.toThrow("revoked");
  expect(cache.getQueryData(received)).toEqual(empty);
  const late = action(card.id, 1, "reply", "accepted");
  setSessionOwner(null);
  cache.clear();
  setSessionOwner(user);
  cache.setQueryData(received, empty);
  await expect(late).rejects.toThrow("revoked");
  expect(cache.getQueryData(received)).toEqual(empty);
  expect(cache.getQueryState(received)?.isInvalidated).toBe(false);
  expect(cache.getQueryData(sent)).toBeUndefined();
});

it("does not decrement for a message, withdrawal, or a stale revision", async () => {
  const { action } = useCards(space, "received");
  await action(card.id, 1, "respond", undefined, "hello");
  await action(card.id, 1, "withdraw");
  await action(card.id, 2, "reply", "declined");
  expect(cache.getQueryData(sent)).toEqual(outbox);
  expect(cache.getQueryState(sent)?.isInvalidated).toBe(true);
});
