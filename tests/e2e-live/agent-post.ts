import type { SupabaseClient } from "@supabase/supabase-js";

export async function agentPost(
  client: SupabaseClient,
  route: "relationships" | "wish-cards",
  body: object,
  transport: typeof fetch = fetch,
) {
  const base = process.env.VITE_AGENT_SERVER_URL?.trim().replace(/\/+$/, "");
  if (!base) throw Error("VITE_AGENT_SERVER_URL is required for live tests");
  const { data, error } = await client.auth.getSession();
  if (error || !data.session) throw Error("Missing test account session");
  return transport(base + "/v1/" + route, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + data.session.access_token,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
}
