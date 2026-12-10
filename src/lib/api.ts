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
): Promise<T> {
  if (!supabase) throw Error("尚未配置后端");
  const agentPath = AGENT_SERVER_ROUTES[fn];
  const agentEndpoint = agentPath ? agentServerUrl(agentPath) : null;
  if (agentEndpoint) {
    const session = (await supabase.auth.getSession()).data.session;
    if (!session) throw Error("登录已过期，请重新登录。");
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
  const { data, error } = await supabase.functions.invoke(fn, { body });
  if (error) {
    let message = "请求失败，请检查网络和登录状态。";
    if (error.context instanceof Response) {
      const result = await error.context.json().catch(() => null);
      if (typeof result?.message === "string") message = result.message;
    }
    throw Error(message);
  }
  return data as T;
}
export function requireClient() {
  if (!supabase) throw Error("尚未配置后端");
  return supabase;
}
