import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setSessionOwner } from "../lib/session-boundary";

const { getSession, rpc } = vi.hoisted(() => ({ getSession: vi.fn(), rpc: vi.fn() }));
vi.mock("../lib/client", () => ({ supabase: { auth: { getSession }, rpc } }));

const response = (id: string) => ({
  data: { session: { user: { id }, access_token: "session-" + id } },
});
const send = vi.fn();
beforeEach(() => {
  vi.stubEnv("VITE_AGENT_SERVER_URL", "https://agent.fixture.invalid");
  vi.stubGlobal("fetch", send);
  setSessionOwner("A");
});
afterEach(() => {
  setSessionOwner(null);
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it("does not close a space as the account now in storage", async () => {
  const { invoke } = await import("../lib/api");
  getSession.mockResolvedValue(response("B"));
  await expect(invoke("relationships", { action: "leave" }, "A")).rejects.toThrow("登录状态已变化");
  expect(send).not.toHaveBeenCalled();
});

it.each(["personal_memory_state", "personal_portraits", "rename_relationship", "correct_memory"])(
  "stops %s before the deferred RPC can run with a different identity",
  async (name) => {
    const { ownedRpc } = await import("../lib/api");
    const then = vi.fn();
    rpc.mockReturnValue({ setHeader: vi.fn(), then });
    getSession.mockResolvedValue(response("B"));
    await expect(ownedRpc("A", name)).rejects.toThrow("登录状态已变化");
    expect(then).not.toHaveBeenCalled();
  },
);

it("ignores success from an old session even after signing back into the same account", async () => {
  const { invoke } = await import("../lib/api");
  getSession.mockResolvedValue(response("A"));
  send.mockImplementationOnce(async () => {
    setSessionOwner(null);
    setSessionOwner("A");
    return Response.json({ ok: true });
  });
  await expect(invoke("relationships", { action: "leave" }, "A")).rejects.toThrow("账号已切换");
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0][1].headers.Authorization).toBe("Bearer session-A");
});
