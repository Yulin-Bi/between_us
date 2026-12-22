import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  authDestination,
  pendingEmail,
  rememberVerification,
  forgetVerification,
} from "../features/auth/verification";
import { spaceAttempts } from "../features/spaces/create-intent";

const values = new Map<string, string>();
beforeEach(() => {
  vi.stubGlobal("sessionStorage", {
    getItem: (k: string) => values.get(k) ?? null,
    setItem: (k: string, value: string) => values.set(k, value),
    removeItem: (k: string) => values.delete(k),
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  values.clear();
});

it("only forwards valid invitations", () => {
  const valid = "/join#" + "a".repeat(64);
  expect(authDestination(valid)).toBe(valid);
  for (const target of [
    "//evil.invalid",
    valid + "?",
    "/join#invalid",
    null,
    "/admin",
  ])
    expect(authDestination(target)).toBe("/spaces");
});

it("restores just the pending address for the current verification entry", () => {
  vi.useFakeTimers();
  const address = "test@example.invalid";
  rememberVerification("register:a", address);
  expect(pendingEmail("register:a")).toBe(address);
  expect(pendingEmail("reset:a")).toBe("");
  expect(pendingEmail("register:a")).toBe("");
  rememberVerification("register:a", address);
  vi.advanceTimersByTime(600001);
  expect(pendingEmail("register:a")).toBe("");
  rememberVerification("register:a", address);
  forgetVerification();
  expect(values.size).toBe(0);
});

it("recovers an unacknowledged create across refresh without storing a plaintext name", async () => {
  const first = await spaceAttempts()("me", "同一个名称", "friend");
  expect([...values.values()].join()).not.toContain("同一个名称");
  const current = spaceAttempts();
  const retry = await current("me", "同一个名称", "friend");
  expect(retry.id).toBe(first.id);
  expect((await current("other", "同一个名称", "friend")).id).not.toBe(
    first.id,
  );
  expect((await current("me", "同一个名称", "family")).id).not.toBe(first.id);
  expect((await current("me", "另一个名称", "friend")).id).not.toBe(first.id);
  retry.acknowledge();
  const fresh = await current("me", "同一个名称", "friend");
  expect(fresh.id).not.toBe(first.id);
  first.acknowledge();
  expect((await current("me", "同一个名称", "friend")).id).toBe(fresh.id);
});

it("keeps separate retry IDs when the tab can read storage but writes fail", async () => {
  vi.stubGlobal("sessionStorage", {
    getItem: () => null,
    setItem: () => {
      throw Error("quota");
    },
  });
  const current = spaceAttempts();
  const first = await current("me", "名称", "friend");
  const other = await current("other", "名称", "friend");
  expect(other.id).not.toBe(first.id);
  expect((await current("me", "名称", "friend")).id).toBe(first.id);
});

it("keeps tab-local fallback when storage is disabled", async () => {
  vi.stubGlobal("sessionStorage", undefined);
  rememberVerification("register:a", "test@example.invalid");
  expect(pendingEmail("register:a")).toBe("");
  const current = spaceAttempts();
  const first = await current("me", "名称", "friend");
  expect((await current("me", "名称", "friend")).id).toBe(first.id);
});
