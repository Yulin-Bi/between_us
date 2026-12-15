import { afterEach, expect, it, vi } from "vitest";
import { exportPages, PagedMemoryExport, savePrivateExport } from "../lib/private-export";
import { inviteCheckCode } from "../lib/invitation-check";

const plugin = vi.hoisted(() => ({
  choose: vi.fn(),
  write: vi.fn(),
  abort: vi.fn(),
  getPlatform: vi.fn(),
}));
vi.mock("@capacitor/core", () => ({
  Capacitor: plugin,
  registerPlugin: () => plugin,
}));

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

it("streams nested memory pages, follows short pages and keeps the original schema", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "one" });
  const first = { id: "a", content: "🌱".repeat(40000) };
  const second = { id: "b", content: "第二页" };
  const state = { version: 1, entries: [], paused: false };
  const read = vi.fn(async (after: string | null) => {
    if (after === null) return { state, memories: [first], next: "a" };
    expect(plugin.write).toHaveBeenCalled();
    return { memories: [second], next: null };
  });
  await savePrivateExport({ personalMemory: new PagedMemoryExport(read), end: true });
  expect(read.mock.calls).toEqual([[null], ["a"]]);
  const json = plugin.write.mock.calls.map(([part]) => part.chunk).join("");
  expect(JSON.parse(json)).toEqual({ personalMemory: { ...state, memories: [first, second] }, end: true });
});

it("aborts malformed or repeated memory pages and never reads after picker cancellation", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValueOnce({ cancelled: true }).mockResolvedValue({ ticket: "two" });
  plugin.abort.mockResolvedValue(undefined);
  const read = vi.fn(async () => ({ state: { entries: [] }, memories: [{ id: "same" }], next: "same" }));
  const payload = { personalMemory: new PagedMemoryExport(read) };
  expect(await savePrivateExport(payload)).toBe("cancelled");
  expect(read).not.toHaveBeenCalled();
  await expect(savePrivateExport(payload)).rejects.toThrow("顺序");
  expect(read).toHaveBeenCalledTimes(2);
  expect(plugin.abort).toHaveBeenCalledWith({ ticket: "two" });
});

it("waits for the last UTF-8 chunk and handles a surrogate on the boundary", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "one" });
  const fixture = { text: "中".repeat(65535 - '{"text":"'.length) + "🌱尾" };
  let done = false;
  plugin.write.mockImplementation(async ({ last }) => {
    if (last) done = true;
  });
  expect(await savePrivateExport(fixture)).toBe("saved");
  expect(done).toBe(true);
  const chunks = plugin.write.mock.calls.map(([args]) =>
    Buffer.from(args.chunk),
  );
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
  vi.stubGlobal("URL", {
    createObjectURL: () => "blob:fixture",
    revokeObjectURL,
  });
  vi.stubGlobal("document", {
    body: { append: vi.fn() },
    createElement: () => a,
  });
  expect(await savePrivateExport({})).toBe("requested");
  expect(a.click).toHaveBeenCalledOnce();
  expect(a.remove).toHaveBeenCalledOnce();
  vi.runAllTimers();
  expect(revokeObjectURL).toHaveBeenCalledWith("blob:fixture");
});

it.each(["insert", "delete"])(
  "does not duplicate or skip stable rows after a concurrent %s",
  async (change) => {
    plugin.getPlatform.mockReturnValue("android");
    plugin.choose.mockResolvedValue({ ticket: "cursor" });
    const records = Array.from({ length: 501 }, (_, index) => ({
      id: String(index + 1).padStart(4, "0"),
      content: "测试行🌱".repeat(50),
    }));
    const expected = [...records];
    const notes = exportPages("id", async (after, count) => {
      if (after) {
        expect(after).toBe("0500");
        expect(plugin.write).toHaveBeenCalled();
        if (change === "delete") records.shift();
        else records.unshift({ id: "0000", content: "new" });
      }
      return records.filter((row) => !after || row.id > after).slice(0, count);
    });
    expect(await savePrivateExport({ notes })).toBe("saved");
    const parts = plugin.write.mock.calls.map(([part]) => part);
    expect(
      parts.every(
        (part, i) =>
          part.chunk.length <= 65536 && part.last === (i === parts.length - 1),
      ),
    ).toBe(true);
    expect(JSON.parse(parts.map((part) => part.chunk).join("")).notes).toEqual(
      expected,
    );
  },
);

it("aborts native staging without publishing the last chunk on a mid-stream failure", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "failure" });
  plugin.abort.mockResolvedValue(undefined);
  async function* records() {
    yield [{ content: "x".repeat(70000) }];
    throw Error("read failed");
  }
  await expect(savePrivateExport({ notes: records() })).rejects.toThrow(
    "read failed",
  );
  expect(plugin.write).toHaveBeenCalledTimes(1);
  expect(plugin.write.mock.calls[0][0].last).toBe(false);
  expect(plugin.abort).toHaveBeenCalledWith({ ticket: "failure" });
});

it("forwards cancellation while the native provider is copying the final chunk", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "in-flight" });
  const controller = new AbortController();
  let fail!: (reason: Error) => void;
  plugin.write.mockImplementation(
    () =>
      new Promise((_, reject) => {
        fail = reject;
      }),
  );
  plugin.abort.mockImplementation(async () => {
    fail(Error("cancelled"));
  });
  const exporting = savePrivateExport(
    { id: "A" },
    () => true,
    controller.signal,
  );
  await vi.waitFor(() => expect(plugin.write).toHaveBeenCalledOnce());
  expect(plugin.write.mock.calls[0][0].last).toBe(true);
  controller.abort();
  await expect(exporting).rejects.toThrow("cancelled");
  expect(plugin.abort).toHaveBeenCalledOnce();
  expect(plugin.abort).toHaveBeenCalledWith({ ticket: "in-flight" });
});

it("does not release a completed export when the screen unmounts later", async () => {
  plugin.getPlatform.mockReturnValue("android");
  plugin.choose.mockResolvedValue({ ticket: "complete" });
  const controller = new AbortController();
  expect(await savePrivateExport({}, () => true, controller.signal)).toBe(
    "saved",
  );
  controller.abort();
  expect(plugin.abort).not.toHaveBeenCalled();
});
