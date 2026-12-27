import { expect, it } from "vitest";
import { AnswerSaveQueue } from "../features/memory/answer-save-queue";
import type { PersonalMemory } from "../lib/memory/types";

it("rapid navigation serializes slow writes with the returned version", async () => {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const writes: number[] = [];
  const queue = new AnswerSaveQueue(7, async (_answers, version) => {
    writes.push(version);
    if (version === 7) await gate;
    return { version: version + 1 } as PersonalMemory;
  });
  const first = queue.save({ care: "one" }, false);
  const second = queue.save({ care: "one", tone: "two" }, false);
  await Promise.resolve();
  expect(writes).toEqual([7]);
  release();
  await Promise.all([first, second]);
  expect(writes).toEqual([7, 8]);
});

it("a failed write blocks later snapshots until an explicit retry, preserving the conflict version", async () => {
  let fail = true;
  const writes: number[] = [];
  const queue = new AnswerSaveQueue(3, async (_answers, version) => {
    writes.push(version);
    if (fail) throw Error("offline");
    return { version: version + 1 } as PersonalMemory;
  });
  await expect(queue.save({ care: "draft" }, false)).rejects.toThrow("offline");
  await expect(queue.save({ care: "new draft" }, false)).rejects.toThrow(
    "重试保存",
  );
  expect(writes).toEqual([3]);
  fail = false;
  await queue.save({ care: "new draft" }, false, true);
  expect(writes).toEqual([3, 3]);
});
