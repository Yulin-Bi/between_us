import { expect, it } from "vitest";
import { compareMessages } from "../features/assistant/message-order";
it("orders whole seconds and fractional seconds by time without losing adjacent turns", () => {
  const question = { role: "user" as const, created_at: "2026-12-23T01:00:00Z" };
  const answer = { role: "assistant" as const, created_at: "2026-12-23T01:00:00.001Z" };
  const next = { ...question, created_at: "2026-12-23T09:00:00.001001+08:00" };
  expect([next, answer, question].sort(compareMessages)).toEqual([question, answer, next]);
});
it("keeps transaction-paired questions before answers without moving later questions ahead of earlier replies", () => {
  const messages = [
    { id: "a2", role: "assistant" as const, created_at: "2026-10-19T00:02:00Z" },
    { id: "u2", role: "user" as const, created_at: "2026-10-19T00:02:00Z" },
    { id: "a1", role: "assistant" as const, created_at: "2026-10-19T00:01:00Z" },
    { id: "u1", role: "user" as const, created_at: "2026-10-19T00:01:00Z" },
  ];
  expect(messages.sort(compareMessages).map(message => message.id)).toEqual(["u1", "a1", "u2", "a2"]);
});
