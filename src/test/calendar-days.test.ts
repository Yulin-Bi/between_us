import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchCalendarActiveDays } from "../lib/calendar";
import { setSessionOwner } from "../lib/session-boundary";

const rpc = vi.fn();
vi.mock("../lib/api", () => ({
  requireClient: () => ({
    rpc,
    auth: {
      getSession: async () => ({
        data: { session: { access_token: "token", user: { id: "account" } } },
      }),
    },
  }),
}));

beforeEach(() => { setSessionOwner("account"); });
afterEach(() => {
  rpc.mockReset();
  setSessionOwner(null);
});

function request(data: unknown) {
  const response = Object.assign(Promise.resolve({ data, error: null }), { setHeader: vi.fn() });
  const abortSignal = vi.fn(() => response);
  rpc.mockReturnValueOnce({ abortSignal });
  return { response, abortSignal };
}

it("binds the requested scope, abort signal and login for scalar and row-shaped month markers", async () => {
  const signal = new AbortController().signal;
  for (const data of [["2028-02-01"], [{ day: "2028-02-01" }]]) {
    const { response, abortSignal } = request(data);
    const days = await fetchCalendarActiveDays("account", "2028-02", {
      source: "cards", relationshipId: "pair", filter: "received",
    }, signal);
    expect(days).toEqual(new Set(["2028-02-01"]));
    expect(abortSignal).toHaveBeenCalledWith(signal);
    expect(response.setHeader).toHaveBeenCalledWith("x-expected-user-id", "account");
    expect(rpc).toHaveBeenLastCalledWith("calendar_active_days", {
      p_source: "cards", p_month: "2028-02-01", p_relationship_id: "pair", p_filter: "received",
    });
  }
});

it("rejects other months and a stale login before data reaches the picker", async () => {
  const load = () => fetchCalendarActiveDays("account", "2028-02", {
    source: "notes", relationshipId: "pair",
  }, new AbortController().signal);
  request(["2028-03-01"]);
  await expect(load()).rejects.toThrow("情绪记录日期读取失败");
  request(["2028-02-01"]);
  const prior = load();
  setSessionOwner(null);
  setSessionOwner("account");
  await expect(prior).rejects.toThrow("登录状态已变化");
});
