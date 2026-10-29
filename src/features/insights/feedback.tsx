import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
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
    <details className="advice-feedback">
      <summary>{saved ? "查看或修改我的反馈" : "这条建议有帮助吗？"}</summary>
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
        />
      )}
    </details>
  );
}
function FeedbackEditor({
  adviceId,
  saved,
  disabled,
}: {
  adviceId: string;
  saved?: Feedback;
  disabled: boolean;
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
    } catch {
      setError("反馈保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="form">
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
            onClick={() => setFeedback(value)}
          >
            {label}
          </button>
        ))}
      </div>
      <label>
        补充原因（可选）
        <select
          aria-label="补充原因"
          disabled={disabled || busy}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        >
          <option value="">不补充</option>
          <option value="too_generic">太笼统</option>
          <option value="not_relevant">不符合当下</option>
          <option value="offensive">有点冒犯</option>
        </select>
      </label>
      <p className="tiny-label">
        反馈只调整给你的建议，不改变对方画像。“暂时不需要”暂停此类关怀建议 7
        天；“有点冒犯”暂停 14 天。
      </p>
      {saved && (
        <p role="status" className="tiny-label">
          反馈已保存，可以修改。已开始的暂停不会因修改而提前结束。
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      <Button
        variant="outline"
        disabled={disabled || busy || !feedback}
        onClick={() => void submit()}
      >
        {busy ? "保存中…" : "保存反馈"}
      </Button>
    </div>
  );
}
