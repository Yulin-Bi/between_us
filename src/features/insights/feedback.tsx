import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
import {
  deleteAdvicePlaybookRule,
  submitAdviceFeedback,
  type AdviceFeedbackReason,
  type AdviceFeedbackValue,
} from "./advice";
import {
  fetchAdvicePlaybook,
  type AcePlaybookRule,
} from "../../lib/agent-client";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";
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
  const cache = useQueryClient();
  const [removingKey, setRemovingKey] = useState<string | null>(null);
  const [error, setError] = useState("");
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
  const handleRemoveRule = async (relationshipId: string, ruleId: string) => {
    const key = `${relationshipId}:${ruleId}`;
    if (removingKey) return;
    const active = sessionGuard(user);
    if (!active()) return;
    setRemovingKey(key);
    setError("");
    try {
      await deleteAdvicePlaybookRule(user, relationshipId, ruleId);
      if (!active()) return;
      await cache.invalidateQueries({ queryKey: ["advice-playbook", user] });
    } catch (e) {
      if (active()) {
        setError(e instanceof Error ? e.message : "偏好移除失败，请重试。");
      }
    } finally {
      if (active()) setRemovingKey(null);
    }
  };
  const groups = query.data ?? [];
  const totalRules = groups.reduce((acc, g) => acc + g.rules.length, 0);
  if (!totalRules) return null;
  return (
    <details className="d1-advice-playbook">
      <summary className="d1-advice-playbook-head">
        <span className="d1-advice-playbook-title">
          <span className="d1-advice-playbook-icon" aria-hidden="true">
            <Icon name="agent" size={14} weight="duotone" />
          </span>
          <span>Mango 已记住 {totalRules} 条相处偏好</span>
        </span>
        <Icon name="next" size={14} className="d1-playbook-chevron" />
      </summary>
      <div className="d1-advice-playbook-body">
        {groups.map((group) => (
          <div key={group.relationshipId} className="d1-playbook-group">
            {groups.length > 1 && (
              <p className="d1-playbook-space">{spaceName(group.relationshipId)}</p>
            )}
            <ul className="d1-playbook-list">
              {group.rules.slice(0, 6).map((rule: AcePlaybookRule) => {
                const key = `${group.relationshipId}:${rule.id}`;
                return (
                  <li key={rule.id} className="d1-playbook-rule">
                    <span className="d1-playbook-tag">
                      {sectionLabels[rule.section] ?? "偏好"}
                    </span>
                    <span className="d1-playbook-text">{rule.content}</span>
                    <button
                      type="button"
                      className="text-action"
                      disabled={removingKey !== null}
                      aria-label={`移除偏好：${rule.content}`}
                      style={{
                        flex: "0 0 auto",
                        fontSize: 12,
                        color: "var(--secondary)",
                        padding: "1px 4px",
                        minHeight: 22,
                      }}
                      onClick={() =>
                        void handleRemoveRule(group.relationshipId, rule.id)
                      }
                    >
                      {removingKey === key ? "移除中…" : "移除"}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
        {error && (
          <p className="d1-feedback-error" role="alert" style={{ margin: 0 }}>
            {error}
          </p>
        )}
      </div>
    </details>
  );
}

export function AdviceFeedback({
  adviceId,
  pageIds = [adviceId],
}: {
  adviceId: string;
  pageIds?: string[];
}) {
  const { user } = useApp();
  const details = useRef<HTMLDetailsElement>(null);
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
        <span className={`d1-feedback-summary-label${saved ? " is-saved" : ""}`}>
          {saved && <Icon name="check" size={13} weight="bold" />}
          <span>{saved ? "反馈已保存 · 修改" : "这条建议有帮助吗？"}</span>
        </span>
        <Icon name="next" size={14} className="d1-feedback-chevron" />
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
          saved={saved}
          disabled={query.isLoading}
          onSaved={() => {
            if (details.current) details.current.open = false;
          }}
        />
      )}
    </details>
  );
}
export function feedbackSupportsReasons(
  feedback?: AdviceFeedbackValue,
): boolean {
  return feedback === "not_helpful";
}

function FeedbackEditor({
  adviceId,
  saved,
  disabled,
  onSaved,
}: {
  adviceId: string;
  saved?: Feedback;
  disabled: boolean;
  onSaved: () => void;
}) {
  const cache = useQueryClient();
  const { user } = useApp();
  const [feedback, setFeedback] = useState<AdviceFeedbackValue | undefined>(
    saved?.feedback,
  );
  const [reason, setReason] = useState<AdviceFeedbackReason | "">(
    saved?.feedback === "not_helpful" ? (saved?.reason ?? "") : "",
  );
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const showReasons = feedbackSupportsReasons(feedback);
  const submit = async () => {
    if (busy || !feedback) return;
    const active = sessionGuard(user);
    setBusy(true);
    setError("");
    try {
      const effectiveReason = showReasons && reason ? reason : null;
      await submitAdviceFeedback(user, adviceId, feedback, effectiveReason);
      if (!active()) return;
      await Promise.all([
        cache.invalidateQueries({
          queryKey: ["advice-feedback", user],
          predicate: ({ queryKey }) =>
            Array.isArray(queryKey[2]) && queryKey[2].includes(adviceId),
        }),
        cache.invalidateQueries({ queryKey: ["advice-playbook", user] }),
      ]);
      if (active()) onSaved();
    } catch {
      if (active()) setError("反馈保存失败，请重试。");
    } finally {
      if (active()) setBusy(false);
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
              if (value !== "not_helpful") setReason("");
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {showReasons && (
        <div
          className="advice-feedback-reasons"
          role="group"
          aria-label="补充原因"
        >
          <span>
            补充原因 <small>可选</small>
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
                className={value === "offensive" ? "is-sensitive" : undefined}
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
          {showReasons && reason === "offensive"
            ? "将暂停此类建议 14 天，并减少生硬语气"
            : feedback === "not_now"
              ? "将暂停此类建议 7 天"
              : showReasons && reason
                ? "Mango 会记住这条偏好，下次调整建议"
                : ""}
        </p>
        <Button
          variant="outline"
          className="d1-feedback-save-btn"
          disabled={disabled || !feedback}
          loading={busy}
          onClick={() => void submit()}
        >
          保存反馈
        </Button>
      </div>
      {error && (
        <p className="d1-feedback-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
