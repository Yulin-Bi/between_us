import { moods } from "../components/brand/dogcat";
import { agentServerUrl, requireClient } from "./api";

export type RecalledMemoryItem = {
  id: string;
  domain: string;
  type: string;
  content: string;
  score: number;
  source: string;
};

const sourceTools = [
  "read_my_memos", "read_my_emotions", "read_shared_agreements", "recall_my_memories",
  "draft_new_todo", "draft_update_todo", "draft_complete_todo", "draft_new_memo", "draft_action_suggestion",
] as const;

export type ToolCallTrace = {
  tool: (typeof sourceTools)[number];
  count?: number;
  kind?: "memo" | "todo" | "todo_update" | "todo_complete" | "wish_card" | "invitation";
  mode?: "list" | "count" | "days" | "memory";
  total?: number;
  page?: number;
  limit?: number;
  hasMore?: boolean;
  truncated?: boolean;
  keyword?: boolean;
  status?: "open" | "done" | "overdue";
  dateField?: "created" | "due" | "completed";
  startDate?: string;
  endDate?: string;
  mood?: keyof typeof moods | "distress";
  outcome?: "ok" | "empty" | "budget";
  personalCount?: number;
  sharedCount?: number;
};

function isDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function isOneOf<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === "string" && allowed.includes(value as T);
}

// Only display and retain bounded metadata, including when replaying legacy rows.
// In particular, never spread the tool's arguments, record bodies or a query into the UI.
function parseToolCall(input: unknown): ToolCallTrace[] {
  if (!input || typeof input !== "object") return [];
  const row = input as Record<string, unknown>;
  if (!isOneOf(row.tool, sourceTools)) return [];
  const trace: ToolCallTrace = { tool: row.tool };
  if (isOneOf(row.kind, ["memo", "todo", "todo_update", "todo_complete", "wish_card", "invitation"] as const)) trace.kind = row.kind;
  if (isOneOf(row.mode, ["list", "count", "days", "memory"] as const)) trace.mode = row.mode;
  if (isOneOf(row.status, ["open", "done", "overdue"] as const)) trace.status = row.status;
  if (isOneOf(row.outcome, ["ok", "empty", "budget"] as const)) trace.outcome = row.outcome;
  if (isOneOf(row.dateField, ["created", "due", "completed"] as const)) trace.dateField = row.dateField;
  if (isDate(row.startDate)) trace.startDate = row.startDate;
  if (isDate(row.endDate)) trace.endDate = row.endDate;
  if (typeof row.mood === "string" && (row.mood === "distress" || Object.hasOwn(moods, row.mood)))
    trace.mood = row.mood as ToolCallTrace["mood"];
  for (const key of ["keyword", "hasMore", "truncated"] as const) {
    if (typeof row[key] === "boolean") trace[key] = row[key];
  }
  for (const key of ["total", "count", "personalCount", "sharedCount", "page", "limit"] as const) {
    const value = row[key];
    const min = key === "page" || key === "limit" ? 1 : 0;
    if (typeof value === "number" && Number.isSafeInteger(value) && value >= min) trace[key] = value;
  }
  return [trace];
}

export type DraftAction = {
  kind: "todo" | "todo_update" | "todo_complete" | "memo" | "wish_card" | "invitation";
  title: string;
  detail: string;
  dueDate?: string | null;
  done?: boolean;
  previousTitle?: string;
  previousDueDate?: string | null;
  previousCreatedAt?: string;
  requires_confirmation: boolean;
};

function parseDraftAction(input: unknown): DraftAction[] {
  if (!input || typeof input !== "object") return [];
  const row = input as Record<string, unknown>;
  const title = typeof row.title === "string" ? row.title : "";
  const detail = typeof row.detail === "string" ? row.detail : "";
  if (
    !isOneOf(
      row.kind,
      ["todo", "todo_update", "todo_complete", "memo", "wish_card", "invitation"] as const,
    ) ||
    (!title.trim() && !(row.kind === "memo" && detail.trim())) ||
    row.requires_confirmation !== true
  ) {
    return [];
  }
  const draft: DraftAction = {
    kind: row.kind,
    title,
    detail,
    requires_confirmation: true,
  };
  if (row.kind === "todo" || row.kind === "todo_update") {
    draft.dueDate = isDate(row.dueDate) ? row.dueDate : null;
  }
  if (row.kind === "todo_update") {
    if (typeof row.previousTitle !== "string" || !row.previousTitle.trim()) return [];
    draft.previousTitle = row.previousTitle;
    draft.previousDueDate = isDate(row.previousDueDate) ? row.previousDueDate : null;
    if (typeof row.previousCreatedAt === "string" && row.previousCreatedAt.trim()) {
      draft.previousCreatedAt = row.previousCreatedAt;
    }
  }
  if (row.kind === "todo_complete") {
    if (typeof row.done === "boolean") {
      draft.done = row.done;
    } else if (row.done !== undefined) {
      return [];
    }
    if (isDate(row.dueDate)) {
      draft.dueDate = row.dueDate;
    } else if (row.dueDate === null) {
      draft.dueDate = null;
    }
    if (typeof row.previousTitle === "string" && row.previousTitle.trim()) {
      draft.previousTitle = row.previousTitle;
    }
    if (isDate(row.previousDueDate)) {
      draft.previousDueDate = row.previousDueDate;
    } else if (row.previousDueDate === null) {
      draft.previousDueDate = null;
    }
    if (typeof row.previousCreatedAt === "string" && row.previousCreatedAt.trim()) {
      draft.previousCreatedAt = row.previousCreatedAt;
    }
  }
  return [draft];
}

export type ChatInsight = {
  recalledMemories: RecalledMemoryItem[];
  toolCalls: ToolCallTrace[];
  draftActions: DraftAction[];
  draftStates?: Record<string, "saved" | "dismissed">;
  privacyAudit?: { passed: boolean; violations: string[] };
  contextStats?: Record<string, unknown>;
};

export function parseChatInsight(raw: unknown): ChatInsight | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const obj = raw as Record<string, unknown>;
  const toolCalls = Array.isArray(obj.toolCalls) ? obj.toolCalls.flatMap(parseToolCall) : [];
  const draftActions = Array.isArray(obj.draftActions)
    ? obj.draftActions.flatMap(parseDraftAction)
    : [];
  if (!toolCalls.length && !draftActions.length) return undefined;
  const rawStates =
    obj.draftStates && typeof obj.draftStates === "object"
      ? (obj.draftStates as Record<string, unknown>)
      : undefined;
  const draftStates: Record<string, "saved" | "dismissed"> = {};
  if (rawStates) {
    for (const [k, v] of Object.entries(rawStates)) {
      if (v === "saved" || v === "dismissed") draftStates[k] = v;
    }
  }
  return {
    recalledMemories: [],
    toolCalls,
    draftActions,
    ...(Object.keys(draftStates).length ? { draftStates } : {}),
  };
}

export function isAgentServerEnabled(): boolean {
  return agentServerUrl("/health") !== null;
}

async function postAgentJson<T>(
  path: string,
  body: Record<string, unknown>,
): Promise<T> {
  const url = agentServerUrl(path);
  if (!url) throw Error("尚未配置智能体服务地址");
  const session = (await requireClient().auth.getSession()).data.session;
  if (!session) throw Error("登录已过期，请重新登录。");
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${session.access_token}`,
    },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg =
      typeof data?.detail?.message === "string"
        ? data.detail.message
        : typeof data?.message === "string"
          ? data.message
          : "智能体服务暂时不可用，请稍后重试。";
    throw Error(msg);
  }
  return data as T;
}

export type AcePlaybookRule = {
  id: string;
  section: string;
  content: string;
  helpful: number;
  harmful: number;
  neutral: number;
  updated_at?: string;
};

export async function fetchAdvicePlaybook(
  relationshipId: string,
): Promise<AcePlaybookRule[]> {
  try {
    const db = requireClient();
    const session = (await db.auth.getSession()).data.session;
    if (!session) return [];
    const { data, error } = await db.rpc("get_my_ace_playbook", {
      p_relationship: relationshipId,
    });
    if (!error && Array.isArray(data)) {
      return data as AcePlaybookRule[];
    }
  } catch {
    return [];
  }
  return [];
}

/** Fire-and-forget pgvector sync right after user confirms/forgets a memory in 「个人画像」. */
export async function syncMemoryVectors(): Promise<void> {
  if (!isAgentServerEnabled()) return;
  try {
    await postAgentJson("/v1/memory/sync", {});
  } catch {
    /* background scheduler will reconcile on next cycle */
  }
}
