import { supabase } from "./client";

const AGENT_SERVER_BASE = (import.meta.env.VITE_AGENT_SERVER_URL ?? "")
  .trim()
  .replace(/\/+$/, "");

export function agentServerUrl(path: string): string | null {
  return AGENT_SERVER_BASE ? `${AGENT_SERVER_BASE}${path}` : null;
}

const AGENT_SERVER_ROUTES: Record<string, string> = {
  negotiation: "/v1/negotiation",
  relationships: "/v1/relationships",
  "wish-cards": "/v1/wish-cards",
};

export async function invoke<T>(
  fn: string,
  body: Record<string, unknown>,
  expectedOwner?: string | null,
): Promise<T> {
  if (!supabase) throw Error("尚未配置后端");
  const agentPath = AGENT_SERVER_ROUTES[fn];
  const agentEndpoint = agentPath ? agentServerUrl(agentPath) : null;
  if (!agentEndpoint) {
    throw Error("尚未配置智能体服务地址，请检查环境配置。");
  }
  const session = (await supabase.auth.getSession()).data.session;
  if (!session) throw Error("登录已过期，请重新登录。");
  if (expectedOwner !== undefined && session.user.id !== expectedOwner)
    throw Error("账号已切换，请重新操作。");
  const response = await fetch(agentEndpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${session.access_token}`,
    },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      typeof result?.detail?.message === "string"
        ? result.detail.message
        : typeof result?.message === "string"
          ? result.message
          : "请求失败，请检查网络和登录状态。";
    throw Error(detail);
  }
  return result as T;
}
export function requireClient() {
  if (!supabase) throw Error("尚未配置后端");
  return supabase;
}
