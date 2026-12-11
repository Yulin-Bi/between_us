import { agentServerUrl, requireClient } from "./api";

export type RecalledMemoryItem = {
  id: string;
  domain: string;
  type: string;
  content: string;
  score: number;
  source: string;
};

export type ToolCallTrace = {
  tool: string;
  count?: number;
  kind?: string;
};

export type DraftAction = {
  kind: "todo" | "wish_card";
  title: string;
  detail: string;
  requires_confirmation: boolean;
};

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
  const recalledMemories = Array.isArray(obj.recalledMemories)
    ? (obj.recalledMemories as RecalledMemoryItem[])
    : [];
  const toolCalls = Array.isArray(obj.toolCalls)
    ? (obj.toolCalls as ToolCallTrace[])
    : [];
  const draftActions = Array.isArray(obj.draftActions)
    ? (obj.draftActions as DraftAction[])
    : [];
  if (!recalledMemories.length && !toolCalls.length && !draftActions.length)
    return undefined;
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
    recalledMemories,
    toolCalls,
    draftActions,
    ...(Object.keys(draftStates).length ? { draftStates } : {}),
    privacyAudit: obj.privacyAudit as ChatInsight["privacyAudit"],
    contextStats: obj.contextStats as ChatInsight["contextStats"],
  };
}

export type AdviceFeedbackEvolutionResponse = {
  workspace_id: string;
  vote: "helpful" | "not_helpful" | "not_now";
  updated_rule_ids: string[];
  distilled_rule: {
    id: string;
    section: string;
    content: string;
  } | null;
  total_rules: number;
};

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

export function submitAdviceEvolutionFeedback(payload: {
  relationshipId: string;
  adviceId: string;
  vote: "helpful" | "not_helpful" | "not_now";
  appliedRuleIds?: string[];
  suggestionText?: string;
  reason?: string;
}) {
  return postAgentJson<AdviceFeedbackEvolutionResponse>(
    "/v1/advice/feedback",
    payload,
  );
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
    const { data, error } = await requireClient().rpc("get_my_ace_playbook", {
      p_relationship: relationshipId,
    });
    if (!error && Array.isArray(data)) {
      return data as AcePlaybookRule[];
    }
  } catch {
    /* fallback to agent-server HTTP endpoint below */
  }
  const url = agentServerUrl(`/v1/advice/playbook/${relationshipId}`);
  if (!url) return [];
  const session = (await requireClient().auth.getSession()).data.session;
  if (!session) return [];
  try {
    const res = await fetch(url, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    });
    if (!res.ok) return [];
    const body = (await res.json()) as { rules?: AcePlaybookRule[] };
    return Array.isArray(body?.rules) ? body.rules : [];
  } catch {
    return [];
  }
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
