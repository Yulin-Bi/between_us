import type { SupabaseClient } from "@supabase/supabase-js";
// No SDK client, environment lookup or cloud session in the standalone demo.
export const supabase = null as SupabaseClient | null;
export const configError = null;
