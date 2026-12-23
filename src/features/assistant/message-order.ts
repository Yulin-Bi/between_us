type Message = { created_at: string; role: "user" | "assistant" };

// PostgreSQL may omit trailing zeroes. Date.parse handles offsets but drops
// the last three digits of a microsecond timestamp.
function micros(timestamp: string) {
  const fraction = timestamp.match(/\.(\d+)/)?.[1] ?? "";
  return Number(fraction.slice(3, 6).padEnd(3, "0"));
}

export function compareMessages(a: Message, b: Message) {
  return Date.parse(a.created_at) - Date.parse(b.created_at)
    || micros(a.created_at) - micros(b.created_at)
    || (a.role === b.role ? 0 : a.role === "user" ? -1 : 1);
}
