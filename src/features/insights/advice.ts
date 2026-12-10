import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
const settingsSchema = z.array(
  z.object({
    relationship_id: z.string(),
    enabled: z.boolean(),
  }),
);
export type AdviceSetting = z.infer<typeof settingsSchema>[number];
export function useAdviceSettings() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["advice-settings", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationship_advice_settings")
        .select("relationship_id,enabled")
        .eq("owner_id", user!);
      if (error) throw Error("设置读取失败");
      return settingsSchema.parse(data);
    },
  });
}
export async function saveAdviceSettings(
  items: {
    relationshipId: string;
    enabled: boolean;
  }[],
) {
  // P0-02：直接传数组（jsonb 参数）；此前 JSON.stringify 会把数组变成字符串标量，
  // RPC 内部 jsonb_array_elements 报错，且错误被吞掉导致 UI 假装保存成功。
  const { error } = await requireClient().rpc("set_advice_settings", { items });
  if (error) throw Error("设置保存失败");
}
/** 空间设置页的单空间开关：只改这一个空间，不影响其他空间的设置和每日水位。 */
export async function saveAdviceSetting(
  relationshipId: string,
  enabled: boolean,
) {
  const { error } = await requireClient().rpc("set_advice_setting", {
    p_relationship: relationshipId,
    p_enabled: enabled,
  });
  if (error) throw Error("设置保存失败");
}
const adviceSchema = z.array(
  z.object({
    id: z.string(),
    relationship_id: z.string(),
    title: z.string().catch(""),
    advice: z.string(),
    is_read: z.boolean().catch(false),
    accepted: z.boolean().catch(false),
    applied_rule_ids: z.array(z.string()).catch([]),
    created_at: z.string(),
  }),
);
export type AdviceItem = z.infer<typeof adviceSchema>[number];
export function useAdvice() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["relationship-advice", user],
    enabled: !!user,
    staleTime: 3 * 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationship_advice")
        .select(
          "id,relationship_id,title,advice,is_read,accepted,applied_rule_ids,created_at",
        )
        .eq("target_user_id", user!)
        .order("created_at", { ascending: false })
        .limit(20);
      if (error) throw Error("建议读取失败");
      return adviceSchema.parse(data);
    },
  });
}
export async function markAdviceRead(adviceId: string) {
  await requireClient().rpc("mark_advice_read", { advice_id: adviceId });
}
/** 用户点「加入建议」：标记 accepted，出现在空间建议 tab。 */
export async function acceptAdvice(adviceId: string) {
  await requireClient().rpc("accept_advice", { advice_id: adviceId });
}
