import { createClient } from "@supabase/supabase-js";
import { reconnectAfterMs } from "./realtime-timing";
const url = import.meta.env.VITE_SUPABASE_URL;
const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY;
export const supabase =
  url && key
    ? createClient(url, key, { realtime: { reconnectAfterMs } })
    : null;
export const configError = !supabase
  ? "真实模式缺少 Supabase URL 或 publishable key。请配置 .env.local。"
  : null;
