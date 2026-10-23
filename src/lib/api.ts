import { supabase } from "./client";
export async function invoke<T>(
  fn: string,
  body: Record<string, unknown>,
): Promise<T> {
  if (!supabase) throw Error("尚未配置后端");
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
