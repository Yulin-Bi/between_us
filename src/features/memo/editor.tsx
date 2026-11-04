import { useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  usePersonalItem,
  usePersonalItems,
  type PersonalItem,
} from "./service";
import { Button } from "../../components/ui/button";
import { PageIntro } from "../../components/page-primitives";
import { recordLength, RECORD_LIMIT } from "../../lib/record-content";
import { Loading } from "../../components/ui/loading";
export function MemoEditor() {
  const { itemId } = useParams();
  const item = usePersonalItem(itemId);
  if (itemId && item.isLoading) return <Loading label="正在读取记录" />;
  if (itemId && (item.error || !item.data))
    return (
      <div role="alert">
        记录不存在或暂时无法读取。
        <Link className="back" to="/memo">
          返回个人备忘
        </Link>
      </div>
    );
  return <MemoForm key={itemId ?? "new"} item={item.data ?? undefined} />;
}
function MemoForm({ item }: { item?: PersonalItem }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const query = usePersonalItems("all");
  const [kind, setKind] = useState<"memo" | "todo">(
    item?.kind ?? (params.get("kind") === "memo" ? "memo" : "todo"),
  );
  const [content, setContent] = useState(item?.content ?? "");
  const [due, setDue] = useState(item?.due_at ?? "");
  const [id] = useState(item?.id ?? crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <div className="personal-hub memo-editor-page">
      <PageIntro
        kicker="JUST FOR ME"
        title={item ? "修改记录" : "新建记录"}
        description=""
        to="/memo"
        back="个人备忘"
      />
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await query.save(
              {
                kind,
                content,
                due_at: kind === "todo" && due ? due : null,
                completed_at:
                  kind === "todo" ? (item?.completed_at ?? null) : null,
              },
              id,
              !!item,
            );
            navigate("/memo?filter=" + kind);
          } catch (e) {
            setError(e instanceof Error ? e.message : "保存失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        <fieldset className="type-picker">
          <legend>类型</legend>
          <div className="segmented">
            {(["todo", "memo"] as const).map((value) => (
              <button
                key={value}
                type="button"
                disabled={busy}
                aria-pressed={kind === value}
                onClick={() => setKind(value)}
              >
                {value === "todo" ? "待办" : "随记"}
              </button>
            ))}
          </div>
        </fieldset>
        <label>
          记录内容
          <textarea
            aria-label="个人记录内容"
            required
            aria-describedby="memo-length"
            value={content}
            disabled={busy}
            onChange={(e) => setContent(e.target.value)}
            placeholder="例如：周五记得买洗衣液"
          />
        </label>
        <small id="memo-length" role="status">
          {recordLength(content)} / {RECORD_LIMIT} 字
          {recordLength(content) > RECORD_LIMIT && " · 原文已保留，请精简到 520 字后保存。"}
        </small>
        {kind === "todo" ? (
          <label>
            计划日期（可选）
            <input
              type="date"
              value={due}
              disabled={busy}
              onChange={(e) => setDue(e.target.value)}
            />
          </label>
        ) : (
          <></>
        )}
        {error && <p role="alert">{error}</p>}
        <Button disabled={busy || recordLength(content) > RECORD_LIMIT}>
          {busy ? "正在保存…" : item ? "保存修改" : "保存记录"}
        </Button>

      </form>
    </div>
  );
}
