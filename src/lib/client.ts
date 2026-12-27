import { createClient } from "@supabase/supabase-js";
import { reconnectAfterMs } from "./realtime-timing";
const url = import.meta.env.VITE_SUPABASE_URL;
const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY;
export const supabase =
  url && key
    ? createClient(url, key, {
        // Brief route changes reuse the socket. The visibility grace period
        // already covers tab switches before we remove the last channel.
        realtime: { reconnectAfterMs, disconnectOnEmptyChannelsAfterMs: 2000 },
      })
    : null;
export const configError = !supabase
  ? "真实模式缺少 Supabase URL 或 publishable key。请配置 .env.local。"
  : null;
