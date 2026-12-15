import { Capacitor, registerPlugin } from "@capacitor/core";

type DocumentPicker = {
  choose(): Promise<{ cancelled: true } | { ticket: string }>;
  write(data: { ticket: string; chunk: string; last: boolean }): Promise<void>;
  abort(data: { ticket: string }): Promise<void>;
};
const picker = registerPlugin<DocumentPicker>("PrivateExport");

const MAX_CHUNK = 64 * 1024;

function paged(value: unknown): value is AsyncIterable<readonly unknown[]> {
  return (
    typeof value === "object" && value !== null && Symbol.asyncIterator in value
  );
}

type MemoryPage = {
  state?: Record<string, unknown>;
  memories: readonly { id: string }[];
  next: string | null;
};

// Start the read only once the output reaches personalMemory. Keep the
// existing nested JSON shape without assembling the entire memory array.
export class PagedMemoryExport {
  constructor(private readonly read: (after: string | null) => Promise<MemoryPage>) {}

  async fields() {
    const first = await this.read(null);
    if (!first?.state || !Array.isArray(first.state.entries))
      throw Error("导出偏好数据无效");
    return { ...first.state, memories: this.pages(first) };
  }

  private async *pages(page: MemoryPage) {
    let previous = "";
    for (;;) {
      if (!Array.isArray(page?.memories)) throw Error("导出记忆数据无效");
      for (const row of page.memories) {
        if (typeof row?.id !== "string" || row.id <= previous)
          throw Error("导出记忆顺序无效");
        previous = row.id;
      }
      yield page.memories;
      if (page.next === null) return;
      if (!page.memories.length || page.next !== previous)
        throw Error("导出游标无效");
      page = await this.read(page.next);
    }
  }
}

async function* jsonFragments(fields: Record<string, unknown>): AsyncGenerator<string> {
  yield "{";
  let first = true;
  for (const [key, value] of Object.entries(fields)) {
    yield (first ? "" : ",") + JSON.stringify(key) + ":";
    first = false;
    if (value instanceof PagedMemoryExport) {
      yield* jsonFragments(await value.fields());
      yield "}";
    } else if (paged(value)) {
      yield "[";
      let comma = "";
      for await (const batch of value) {
        for (const row of batch) {
          yield comma + JSON.stringify(row);
          comma = ",";
        }
      }
      yield "]";
    } else {
      yield JSON.stringify(value) ?? "null";
    }
  }
}

// Keep native bridge messages bounded and finish with a single closing brace.
// Even when the JSON length is a multiple of MAX_CHUNK there is a final message.
export async function* exportJsonChunks(fields: Record<string, unknown>) {
  let buffer = "";
  for await (const part of jsonFragments(fields)) {
    buffer += part;
    while (buffer.length >= MAX_CHUNK) {
      const end = /[\uD800-\uDBFF]/.test(buffer[MAX_CHUNK - 1])
        ? MAX_CHUNK - 1
        : MAX_CHUNK;
      yield { chunk: buffer.slice(0, end), last: false };
      buffer = buffer.slice(end);
    }
  }
  yield { chunk: buffer + "}", last: true };
}

// The cursor column must be unique within one owner and immutable.
// This prevents OFFSET drift without promising a cross-table snapshot.
export async function* exportPages(
  key: string,
  read: (
    after: string | undefined,
    count: number,
  ) => Promise<readonly Record<string, unknown>[]>,
) {
  const size = 500;
  let after: string | undefined;
  while (true) {
    const rows = await read(after, size);
    if (!rows.length) return;
    const cursor = rows[rows.length - 1][key];
    if (typeof cursor !== "string" || cursor === after)
      throw Error("导出游标无效");
    yield rows;
    if (rows.length < size) return;
    after = cursor;
  }
}

export async function savePrivateExport(
  payload: Record<string, unknown>,
  isCurrent: () => boolean = () => true,
  signal?: AbortSignal,
): Promise<"saved" | "cancelled" | "requested"> {
  const check = () => {
    if (signal?.aborted) throw Error("已取消导出。");
    if (!isCurrent()) throw Error("账号已变更，请重新导出。");
  };
  check();
  if (Capacitor.getPlatform() === "android") {
    const selected = await picker.choose();
    if ("cancelled" in selected) return "cancelled";
    const { ticket } = selected;
    // Abort the native copy even if the bridge is still waiting for the last
    // write to finish. A second abort must never target a future export.
    let cleanup: Promise<void> | undefined;
    const stop = () => (cleanup ??= picker.abort({ ticket }).catch(() => {}));
    signal?.addEventListener("abort", stop, { once: true });
    try {
      check();
      for await (const part of exportJsonChunks(payload)) {
        check();
        await picker.write({ ticket, ...part });
      }
      return "saved";
    } catch (error) {
      await stop();
      throw error;
    } finally {
      signal?.removeEventListener("abort", stop);
    }
  }
  const parts: Blob[] = [];
  for await (const { chunk } of exportJsonChunks(payload)) {
    check();
    parts.push(new Blob([chunk]));
  }
  const url = URL.createObjectURL(
    new Blob(parts, { type: "application/json" }),
  );
  const a = document.createElement("a");
  try {
    a.href = url;
    a.download = "between-private-export.json";
    document.body.append(a);
    a.click();
    return "requested";
  } finally {
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }
}
