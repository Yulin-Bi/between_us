import { afterEach, expect, it, vi } from "vitest";
import type { SupabaseClient } from "@supabase/supabase-js";
import {
  forOwner,
  ownerSession,
  setSessionOwner,
} from "../lib/session-boundary";
import { changedSpaces } from "../lib/setting-changes";

afterEach(() => {
  setSessionOwner(null);
});

it("invalidates even a return to the same user during a profile preflight", async () => {
  setSessionOwner("A");
  const client = {
    auth: {
      getSession: async () => ({
        data: { session: { access_token: "A-token", user: { id: "A" } } },
      }),
    },
  } as unknown as SupabaseClient;
  const actor = await ownerSession(client, "A");
  let finish!: () => void;
  const wait = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const request = Object.assign(wait, { setHeader: vi.fn() });
  const check = forOwner(client, "A", request);
  await vi.waitFor(() =>
    expect(request.setHeader).toHaveBeenCalledWith(
      "Authorization",
      "Bearer A-token",
    ),
  );
  setSessionOwner("B");
  setSessionOwner("A");
  finish();
  await expect(check).rejects.toThrow("账号已切换");
  expect(actor.current()).toBe(false);
});

it("only sends changed spaces with the version captured when the form opened", () => {
  const initial = new Map([
    ["A", { enabled: true, version: 2 }],
    ["B", { enabled: false, version: 4 }],
  ]);
  expect(changedSpaces(initial, new Set(["A", "B"]))).toEqual([
    { relationship_id: "B", enabled: true, expected_version: 4 },
  ]);
});
