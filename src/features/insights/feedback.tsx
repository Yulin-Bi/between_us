import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import {
  fetchAdvicePlaybook,
  isAgentServerEnabled,
  submitAdviceEvolutionFeedback,
  type AcePlaybookRule,
} from "../../lib/agent-client";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";
const reasonLabels: Record<string, string> = {
  too_generic: "太笼统，缺少具体贴合当下的小动作",
  not_relevant: "不符合当下节奏或时机",
  offensive: "语气让人不舒服或过于说教",
};
const schema = z.object({
  advice_id: z.string(),
  feedback: z.enum(["helpful", "not_helpful", "not_now"]),
  reason: z.enum(["too_generic", "not_relevant", "offensive"]).nullable(),
  updated_at: z.string(),
});
type Feedback = z.infer<typeof schema>;
const sectionLabels: Record<string, string> = {
  tone: "语气",
  timing: "时机",
  action_strategy: "行动",
  avoidance: "避坑",
  privacy: "边界",
};

export function AdvicePlaybookSummary({
  relationshipIds,
  spaceName,
}: {
  relationshipIds: string[];
  spaceName: (id: string) => string;
}) {
  const { user } = useApp();
  const uniqueIds = Array.from(new Set(relationshipIds.filter(Boolean))).slice(
    0,
    5,
  );
  const query = useQuery({
    queryKey: ["advice-playbook", user, uniqueIds.join(",")],
    enabled: !!user && uniqueIds.length > 0,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const entries = await Promise.all(
        uniqueIds.map(async (rid) => ({
          relationshipId: rid,
          rules: (await fetchAdvicePlaybook(rid)).filter((r) =>
            r.id.startsWith("ace_"),
          ),
        })),
      );
      return entries.filter((e) => e.rules.length > 0);
    },
  });
  const groups = query.data ?? [];
  const totalRules = groups.reduce((acc, g) => acc + g.rules.length, 0);
  if (!totalRules) return null;
  return (
    <details className="advice-feedback" style={{ marginBottom: 12 }}>
      <summary>
        <span>
          <Icon name="agent" size={16} /> Mango 根据你的反馈学到了 {totalRules}{" "}
          条相处偏好
        </span>
        <Icon name="next" size={16} />
      </summary>
      <div className="advice-feedback-editor">
        {groups.map((group) => (
          <div key={group.relationshipId} style={{ marginBottom: 8 }}>
            {groups.length > 1 && (
              <p
                className="advice-feedback-note"
                style={{ fontWeight: 600, marginBottom: 4 }}
              >
                {spaceName(group.relationshipId)}
              </p>
            )}
            <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }}>
              {group.rules.slice(0, 6).map((rule: AcePlaybookRule) => (
                <li key={rule.id} style={{ fontSize: 13 }}>
                  <strong>[{sectionLabels[rule.section] ?? "偏好"}]</strong>{" "}
                  {rule.content}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </details>
  );
}

export function AdviceFeedback({
  adviceId,
  pageIds = [adviceId],
  relationshipId,
  suggestionText,
  appliedRuleIds,
}: {
  adviceId: string;
  pageIds?: string[];
  relationshipId?: string;
  suggestionText?: string;
  appliedRuleIds?: string[];
}) {
  const { user } = useApp();
  const details = useRef<HTMLDetailsElement>(null);
  const [evolvedNote, setEvolvedNote] = useState("");
  const query = useQuery({
    queryKey: ["advice-feedback", user, pageIds],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const result = await requireClient()
        .from("advice_feedback")
        .select("advice_id,feedback,reason,updated_at")
        .eq("user_id", user!)
        .in("advice_id", pageIds);
      if (result.error) throw Error("反馈读取失败");
      return z.array(schema).parse(result.data);
    },
  });
  const saved = query.data?.find((f) => f.advice_id === adviceId);
  return (
    <details className="advice-feedback" ref={details}>
      <summary>
        <span>
          {evolvedNote
            ? evolvedNote
            : saved
              ? "反馈已保存 · 修改"
              : "这条建议有帮助吗？"}
        </span>
        <Icon name="next" size={16} />
      </summary>
      {query.isError ? (
        <p role="alert">
          反馈读取失败。
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      ) : (
        <FeedbackEditor
          key={saved?.updated_at ?? adviceId}
          adviceId={adviceId}
          relationshipId={relationshipId}
          suggestionText={suggestionText}
          appliedRuleIds={appliedRuleIds}
          saved={saved}
          disabled={query.isLoading}
          onSaved={() => {
            if (details.current) details.current.open = false;
          }}
          onEvolved={() => {
            setEvolvedNote("已记下你的偏好，下次建议会跟着调整");
          }}
        />
      )}
    </details>
  );
}
function FeedbackEditor({
  adviceId,
  relationshipId,
  suggestionText,
  appliedRuleIds,
  saved,
  disabled,
  onSaved,
  onEvolved,
}: {
  adviceId: string;
  relationshipId?: string;
  suggestionText?: string;
  appliedRuleIds?: string[];
  saved?: Feedback;
  disabled: boolean;
  onSaved: () => void;
  onEvolved: () => void;
}) {
  const cache = useQueryClient();
  const [feedback, setFeedback] = useState(saved?.feedback),
    [reason, setReason] = useState(saved?.reason ?? "");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const submit = async () => {
    if (busy || !feedback) return;
    setBusy(true);
    setError("");
    try {
      const result = await requireClient().rpc("submit_advice_feedback", {
        p_advice: adviceId,
        p_feedback: feedback,
        p_reason: reason || null,
      });
      if (result.error) throw result.error;
      await cache.invalidateQueries({
        queryKey: ["advice-feedback"],
        predicate: ({ queryKey }) => Array.isArray(queryKey[2]) && queryKey[2].includes(adviceId),
      });
      onSaved();
      if (isAgentServerEnabled() && relationshipId) {
        void submitAdviceEvolutionFeedback({
          relationshipId,
          adviceId,
          vote: feedback,
          appliedRuleIds: appliedRuleIds ?? [],
          suggestionText: suggestionText ?? "",
          reason: reason ? (reasonLabels[reason] ?? reason) : "",
        })
          .then((evo) => {
            if (evo.distilled_rule) {
              onEvolved();
              void cache.invalidateQueries({ queryKey: ["advice-playbook"] });
            }
          })
          .catch(() => {
            /* Supabase feedback already succeeded; evolution sync is best-effort */
          });
      }
    } catch {
      setError("反馈保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="advice-feedback-editor">
      <div
        className="advice-feedback-choices"
        role="group"
        aria-label="建议反馈"
      >
        {(
          [
            ["helpful", "有帮助"],
            ["not_helpful", "没帮助"],
            ["not_now", "暂时不需要"],
          ] as const
        ).map(([value, label]) => (
          <button
            type="button"
            key={value}
            disabled={disabled || busy}
            aria-pressed={feedback === value}
            onClick={() => {
              setFeedback(value);
              if (value === "helpful") setReason("");
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {feedback && feedback !== "helpful" && (
        <div
          className="advice-feedback-reasons"
          role="group"
          aria-label="补充原因"
        >
          <span>
            想补充原因吗 <small>可选</small>
          </span>
          <div>
            {(
              [
                ["too_generic", "太笼统"],
                ["not_relevant", "不符合当下"],
                ["offensive", "有点冒犯"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                disabled={disabled || busy}
                aria-pressed={reason === value}
                onClick={() => setReason(reason === value ? "" : value)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="advice-feedback-footer">
        <p className="advice-feedback-note">
          {reason === "offensive"
            ? "暂停此类建议 14 天，给你留些空间。"
            : feedback === "not_now"
              ? "此类建议会暂停 7 天。"
              : saved
                ? "可以随时修改，已开始的暂停会继续生效。"
                : "只用于调整给你的建议。"}
        </p>
        <Button
          variant="outline"
          disabled={disabled || !feedback}
          loading={busy}
          onClick={() => void submit()}
        >
          保存反馈
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
