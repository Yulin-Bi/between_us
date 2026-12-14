import { Capacitor, registerPlugin } from "@capacitor/core";

type DocumentPicker = {
  choose(): Promise<{ cancelled: true } | { ticket: string }>;
  write(data: { ticket: string; chunk: string; last: boolean }): Promise<void>;
  abort(data: { ticket: string }): Promise<void>;
};
const picker = registerPlugin<DocumentPicker>("PrivateExport");

export async function savePrivateExport(
  payload: object,
  isCurrent: () => boolean = () => true,
): Promise<"saved" | "cancelled" | "requested"> {
  const check = () => {
    if (!isCurrent()) throw Error("账号已变更，请重新导出。");
  };
  check();
  const json = JSON.stringify(payload, null, 2);
  if (Capacitor.getPlatform() === "android") {
    const selected = await picker.choose();
    if ("cancelled" in selected) return "cancelled";
    const { ticket } = selected;
    try {
      // Keep each bridge message bounded even for large histories. Never split
      // a surrogate pair between messages.
      for (let offset = 0; offset < json.length; ) {
        check();
        let end = Math.min(offset + 64 * 1024, json.length);
        if (end < json.length && /[\uD800-\uDBFF]/.test(json[end - 1])) end--;
        await picker.write({ ticket, chunk: json.slice(offset, end), last: end === json.length });
        offset = end;
      }
      return "saved";
    } catch (error) {
      await picker.abort({ ticket }).catch(() => {});
      throw error;
    }
  }
  const url = URL.createObjectURL(new Blob([json], { type: "application/json" }));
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
