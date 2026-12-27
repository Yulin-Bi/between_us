import type { QueryClient } from "@tanstack/react-query";
import { sessionGuard } from "../../lib/session-boundary";

type Draft = {
  sourceMessageId: string;
  draftIndex: number;
  content: string;
};

// Browser history outlives a login. Keep only a random reference there.
export function prepareCardDraft(
  client: QueryClient, owner: string | null, space: string, kind: string, draft: Draft,
) {
  const current = sessionGuard(owner);
  if (!current()) return null;
  const draftRef = crypto.randomUUID();
  client.setQueryData(["chat-card-draft", space, kind, draftRef], { current, draft });
  return { draftRef };
}

export function readCardDraft(client: QueryClient, space: string, kind: string | undefined, state: unknown) {
  if (!state || typeof state !== "object" || !("draftRef" in state) || typeof state.draftRef !== "string")
    return;
  const key = ["chat-card-draft", space, kind, state.draftRef];
  const entry = client.getQueryData<{ current: () => boolean; draft: Draft }>(key);
  if (entry?.current()) return { ...entry.draft, key, current: entry.current };
}
