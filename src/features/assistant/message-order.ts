type Message = { created_at: string; role: "user" | "assistant" };
// The server inserts the question and answer in one transaction, with equal timestamps.
export function compareMessages(a: Message, b: Message) {
  return a.created_at.localeCompare(b.created_at) || (a.role === b.role ? 0 : a.role === "user" ? -1 : 1);
}
