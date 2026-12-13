import type { SupabaseClient } from "@supabase/supabase-js";
export async function invoke<T>(
  _fn: string,
  _body: Record<string, unknown>,
): Promise<T> {
  void _fn;
  void _body;
  throw Error("演示模式不连接云端服务。");
}
export function requireClient(): SupabaseClient {
  throw Error("演示模式不连接云端服务。");
}
