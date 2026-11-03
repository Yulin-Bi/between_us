import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";

const schema = z.object({
  advice_id: z.string(),
  feedback: z.enum(["helpful", "not_helpful", "not_now"]),
  reason: z.enum(["too_generic", "not_relevant", "offensive"]).nullable(),
  updated_at: z.string(),
});
type Feedback = z.infer<typeof schema>;
export function AdviceFeedback({ adviceId }: { adviceId: string }) {
  const { user } = useApp();
  const details = useRef<HTMLDetailsElement>(null);
  const query = useQuery({
    queryKey: ["advice-feedback", user],
    enabled: !demo && !!user,
    queryFn: async () => {
      const result = await requireClient()
        .from("advice_feedback")
        .select("advice_id,feedback,reason,updated_at")
        .eq("user_id", user!)
        .order("updated_at", { ascending: false })
        .limit(100);
      if (result.error) throw Error("反馈读取失败");
      return z.array(schema).parse(result.data);
    },
  });
  const saved = query.data?.find((f) => f.advice_id === adviceId);
  return (
    <details className="advice-feedback" ref={details}>
      <summary>
        <span>{saved ? "反馈已保存 · 修改" : "这条建议有帮助吗？"}</span>
        <Icon name="next" size={13} />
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
          disabled={demo || query.isLoading}
          onSaved={() => {
            if (details.current) details.current.open = false;
          }}
        />
      )}
    </details>
  );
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
      await cache.invalidateQueries({ queryKey: ["advice-feedback"] });
      onSaved();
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
          disabled={disabled || busy || !feedback}
          onClick={() => void submit()}
        >
          {busy ? "保存中…" : "保存反馈"}
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
