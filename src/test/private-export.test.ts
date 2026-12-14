import { afterEach, expect, it, vi } from "vitest";
import { savePrivateExport } from "../lib/private-export";
import { inviteCheckCode } from "../lib/invitation-check";

const plugin = vi.hoisted(() => ({
  choose: vi.fn(),
  write: vi.fn(),
  abort: vi.fn(),
  getPlatform: vi.fn(),
}));
vi.mock("@capacitor/core", () => ({ Capacitor: plugin, registerPlugin: () => plugin }));

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("provides a stable, non-redeemable invitation fingerprint", async () => {
  const a = await inviteCheckCode("a".repeat(64));
  const b = await inviteCheckCode("b".repeat(64));
  expect(a).toMatch(/^[0-9A-F]{5}-[0-9A-F]{5}$/);
  expect(a).not.toEqual(b);
  expect(await inviteCheckCode("a".repeat(64))).toBe(a);
});

it("does not write on Android cancellation", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ cancelled: true });
  expect(await savePrivateExport({})).toBe("cancelled");
  expect(plugin.write).not.toHaveBeenCalled();
});

it("waits for the last UTF-8 chunk and handles a surrogate on the boundary", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "one" });
  const fixture = { text: "中".repeat(65535 - '{\n  "text": "'.length) + "🌱尾" };
  let done = false;
  plugin.write.mockImplementation(async ({ last }) => { if (last) done = true; });
  expect(await savePrivateExport(fixture)).toBe("saved");
  expect(done).toBe(true);
  const chunks = plugin.write.mock.calls.map(([args]) => Buffer.from(args.chunk));
  expect(chunks).toHaveLength(2);
  expect(JSON.parse(Buffer.concat(chunks).toString())).toEqual(fixture);
});

it("reports write failures and rejects a session change during the picker", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "one" });
  plugin.write.mockRejectedValue(new Error("I/O failed"));
  plugin.abort.mockResolvedValue(undefined);
  await expect(savePrivateExport({})).rejects.toThrow("I/O failed");
  const account = vi.fn().mockReturnValueOnce(true).mockReturnValue(false);
  await expect(savePrivateExport({}, account)).rejects.toThrow("账号");
  expect(plugin.write).toHaveBeenCalledTimes(1);
  expect(plugin.abort).toHaveBeenCalledTimes(2);
});

it("reports only a download request on web and releases its resources", async () => {
  vi.useFakeTimers();
  plugin.getPlatform.mockReturnValue("web");
  const a = { click: vi.fn(), remove: vi.fn() };
  const revokeObjectURL = vi.fn();
  vi.stubGlobal("URL", { createObjectURL: () => "blob:fixture", revokeObjectURL });
  vi.stubGlobal("document", { body: { append: vi.fn() }, createElement: () => a });
  expect(await savePrivateExport({})).toBe("requested");
  expect(a.click).toHaveBeenCalledOnce();
  expect(a.remove).toHaveBeenCalledOnce();
  vi.runAllTimers();
  expect(revokeObjectURL).toHaveBeenCalledWith("blob:fixture");
});
