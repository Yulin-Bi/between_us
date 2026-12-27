// A lost response must not turn a retry into a new space. Keep only opaque
// request IDs and input digests for unacknowledged creates in this tab.
type Attempt = { key: string; id: string; until: number };
const lifetime = 24 * 60 * 60_000;

export function spaceAttempts() {
  const fallback = new Map<string, Attempt[]>();

  function read(owner: string) {
    let local = fallback.get(owner);
    if (local) return local.filter((v) => v.until > Date.now());
    local = [];
    try {
      const saved: unknown = JSON.parse(sessionStorage.getItem(owner) ?? "[]");
      if (Array.isArray(saved))
        local = saved.filter(
          (v) =>
            typeof v?.key === "string" &&
            typeof v.id === "string" &&
            /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(v.id),
        );
    } catch {
      // A restricted browser can still retry while this form is mounted.
    }
    return local.filter((v) => v.until > Date.now());
  }

  function write(owner: string, rows: Attempt[]) {
    try {
      if (rows.length) sessionStorage.setItem(owner, JSON.stringify(rows));
      else sessionStorage.removeItem(owner);
    } catch {
      fallback.set(owner, rows);
      return;
    }
    fallback.delete(owner);
  }

  return async (user: string, name: string, type: string) => {
    const owner = "pending-space-create:" + user;
    const bytes = new TextEncoder().encode(JSON.stringify([user, name, type]));
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    const key = Array.from(digest, (v) => v.toString(16).padStart(2, "0")).join(
      "",
    );
    const rows = read(owner);
    const existing = rows.find((v) => v.key === key);
    const id = existing?.id ?? crypto.randomUUID();
    if (!existing)
      write(owner, [
        ...rows.slice(-15),
        { key, id, until: Date.now() + lifetime },
      ]);
    return {
      id,
      acknowledge: () =>
        write(
          owner,
          read(owner).filter((v) => v.id !== id),
        ),
    };
  };
}
