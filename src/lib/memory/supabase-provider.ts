import { forOwner } from "../session-boundary";
import type { SupabaseClient } from "@supabase/supabase-js";
import { syncMemoryVectors } from "../agent-client";
import type {
  MemoryProvider,
  PersonalMemory,
  PreferenceAnswers,
} from "./types";

export class SupabaseMemoryProvider implements MemoryProvider {
  constructor(private readonly client: SupabaseClient, private readonly owner?: string | null) {}
  private async rpc<T>(
    name: string,
    args?: Record<string, unknown>,
  ): Promise<T> {
    const rpc = this.client.rpc(name, args);
    const { data, error } = this.owner === undefined ? await rpc : await forOwner(this.client, this.owner, rpc);
    if (error) {
      if (error.message.includes("PREFERENCES_CONFLICT"))
        throw Error("偏好已在其他页面或设备更新，请重新载入后再修改。");
      throw Error("暂时无法保存或读取个人记忆，请检查网络后重试。");
    }
    return data as T;
  }
  saveAnswers(answers: PreferenceAnswers, version: number, complete = true) {
    return this.rpc<PersonalMemory>("save_personal_preference_answers", {
      p_answers: answers,
      p_version: version,
      p_complete: complete,
    });
  }
  setAnalysis(enabled: boolean) {
    return this.rpc<PersonalMemory>("set_personal_preference_analysis", {
      p_enabled: enabled,
    });
  }
  skipOnboarding() {
    return this.rpc<void>("skip_preference_onboarding");
  }
  async manage(
    id: string,
    action: "confirm" | "archive" | "forget" | "replace" | "restore",
  ) {
    await this.rpc<void>("manage_memory", { p_id: id, p_action: action });
    void syncMemoryVectors();
  }
  restore(sourceTable: string, sourceId: string) {
    return this.rpc<void>("restore_memory_source", {
      p_table: sourceTable,
      p_source: sourceId,
    });
  }
}
