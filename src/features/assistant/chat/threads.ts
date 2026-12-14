import { z } from "zod";
import { requireClient } from "../../../lib/api";
import { forOwner } from "../../../lib/session-boundary";

export type ChatThread = {
  thread_id: string;
  created_at: string;
  message_count: number;
  title: string | null;
  last_message: string | null;
};

const threadSchema = z.object({
  thread_id: z.uuid(),
  created_at: z.string(),
  message_count: z.coerce.number().int().nonnegative(),
  title: z.string().nullable(),
  last_message: z.string().nullable(),
});

export async function listChatThreads(owner: string | null, relationshipId: string, before: Pick<ChatThread, "thread_id" | "created_at"> | null) {
  const client = requireClient();
  const { data, error } = await forOwner(client, owner, client.rpc("chat_threads_page", {
    p_before: before?.created_at ?? null,
    p_id: before?.thread_id ?? null,
    p_relationship: relationshipId,
  }));
  if (error) throw error;
  return z.array(threadSchema).parse(data);
}

export async function deleteChatThread(
  owner: string | null,
  relationshipId: string,
  threadId: string,
) {
  const client = requireClient();
  const { data, error } = await forOwner(client, owner, client.rpc("delete_chat_thread", {
    p_relationship: relationshipId,
    p_thread: threadId,
  }));
  if (error) throw error;
  if (!data) throw Error("这段对话已经不在了");
  return true;
}

export async function deleteAllChatThreads(owner: string | null, relationshipId: string) {
  const client = requireClient();
  const { data, error } = await forOwner(client, owner, client.rpc("delete_all_chat_threads", {
    p_relationship: relationshipId,
  }));
  if (error) throw error;
  return z.coerce.number().int().nonnegative().parse(data);
}

/** 会话列表里的时间：今天显示时刻，昨天显示“昨天”，更早显示日期。 */
export function threadWhen(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const sameDay = date.toDateString() === now.toDateString();
  if (sameDay)
    return date.toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
    });
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return "昨天";
  if (date.getFullYear() === now.getFullYear())
    return `${date.getMonth() + 1}月${date.getDate()}日`;
  return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
}

export function threadTitle(thread: ChatThread) {
  const title = thread.title?.trim() || thread.last_message?.trim();
  return title || "新的对话";
}
