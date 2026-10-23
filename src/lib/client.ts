import { createClient } from "@supabase/supabase-js";
const url = import.meta.env.VITE_SUPABASE_URL;
const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY;
export const demo =
  import.meta.env.VITE_DEMO_MODE === "true" ||
  (import.meta.env.VITE_DEMO_MODE !== "false" && !url && !key);
export const supabase = !demo && url && key ? createClient(url, key) : null;
export const configError =
  !demo && !supabase
    ? "真实模式缺少 Supabase URL 或 publishable key。请配置 .env.local。"
    : null;
