import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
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
  type RepeatRule,
} from "./service";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { recordLength, RECORD_LIMIT } from "../../lib/record-content";
import { Loading } from "../../components/ui/loading";
import { CalendarSheet } from "../../components/calendar-picker";
import { dayKey } from "../reviews/dates";

function formatShortDueLabel(day: string, today: string) {
  if (day === today) return "今天";
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!m) return day;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const tm = /^(\d{4})-(\d{2})-(\d{2})$/.exec(today);
  if (tm) {
    const targetDate = new Date(y, mo - 1, d);
    const todayDate = new Date(Number(tm[1]), Number(tm[2]) - 1, Number(tm[3]));
    const diff = Math.round(
      (targetDate.getTime() - todayDate.getTime()) / 86_400_000,
    );
    if (diff === 1) return "明天";
    if (diff === -1) return "昨天";
  }
  return `${mo}月${d}日`;
}

export function MemoEditor() {
  const { itemId } = useParams();
  return <MemoEditorSession key={itemId ?? "new"} itemId={itemId} />;
}

function MemoEditorSession({ itemId }: { itemId?: string }) {
  const item = usePersonalItem(itemId);
  // Keep the form mounted across refreshes, including a successful null read.
  // The route key and the account provider clear it on navigation/account change.
  const [initial, setInitial] = useState(item.data);
  if (!initial && item.data) setInitial(item.data);
  const original = initial ?? item.data;
  if (itemId && !original && item.isLoading)
    return <Loading label="正在读取记录" />;
  if (itemId && !original)
    return (
      <div role="alert">
        记录不存在或暂时无法读取。
        <Link className="back" to="/memo">
          返回个人备忘
        </Link>
      </div>
    );
  return (
    <>
      {item.isRefetchError && (
        <div role="alert" className="quiet-note">
          未能刷新记录，当前草稿已保留。
          <button
            className="text-action"
            type="button"
            disabled={item.isFetching}
            onClick={() => void item.refetch()}
          >
            重新读取
          </button>
        </div>
      )}
      <MemoForm
        item={original ?? undefined}
        deleted={!!itemId && item.data === null}
      />
    </>
  );
}

function MemoForm({
  item,
  deleted,
}: {
  item?: PersonalItem;
  deleted: boolean;
}) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const query = usePersonalItems("all", { enabled: false });
  const [kind, setKind] = useState<"memo" | "todo">(
    item?.kind ?? (params.get("kind") === "memo" ? "memo" : "todo"),
  );
  const [content, setContent] = useState(item?.content ?? "");
  const [due, setDue] = useState(item?.due_at ?? "");
  const [repeatRule, setRepeatRule] = useState<RepeatRule>(
    item?.repeat_rule ?? null,
  );
  const [newId] = useState(() => crypto.randomUUID());
  const [saveCopy, setSaveCopy] = useState(false);
  const editing = saveCopy ? undefined : item;
  const needsChoice = deleted && !saveCopy;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const today = dayKey(new Date());
  const [calOpen, setCalOpen] = useState(false);
  const [calMonth, setCalMonth] = useState(() => (due || today).slice(0, 7));

  useEffect(() => {
    if (!calOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCalOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [calOpen]);

  const overLimit = recordLength(content) > RECORD_LIMIT;

  return (
    <div className="personal-hub memo-editor-page">
      <div className="prototype-top">
        <Link className="back" to="/memo">
          <Icon name="back" size={17} /> 个人备忘
        </Link>
      </div>
      <h1 className="d1-agreements-title">
        {editing ? "修改记录" : "新建记录"}
      </h1>
      {needsChoice && (
        <div role="alert" className="quiet-note">
          这条记录已在别处删除。草稿仍在，可以另存为新记录。
          <button
            type="button"
            className="text-action"
            disabled={busy}
            onClick={() => {
              setSaveCopy(true);
              setError("");
            }}
          >
            另存为新记录
          </button>
        </div>
      )}

      <div
        className="segmented d1-editor-segment"
        role="group"
        aria-label="选择记录类型"
      >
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

      <form
        className="d1-journal-composer d1-memo-composer"
        onSubmit={async (e) => {
          e.preventDefault();
          if (busy || needsChoice) return;
          setBusy(true);
          setError("");
          try {
            await query.save(
              {
                kind,
                content,
                due_at: kind === "todo" && due ? due : null,
                repeat_rule: kind === "todo" ? repeatRule : null,
              },
              editing?.id ?? newId,
              editing?.updated_at,
            );
            navigate("/memo?filter=" + kind);
          } catch (e) {
            setError(e instanceof Error ? e.message : "保存失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        <label className="d1-journal-field">
          <span className="sr-only">个人记录内容</span>
          <textarea
            id="memo-content-input"
            aria-label="个人记录内容"
            aria-describedby="memo-length"
            required
            rows={4}
            value={content}
            disabled={busy}
            onChange={(e) => setContent(e.target.value)}
            placeholder={
              kind === "todo"
                ? "记一件准备要做的事……"
                : "记下此刻想留住的事或念头……"
            }
          />
        </label>
        {kind === "todo" && (
          <div className="d1-repeat-row" role="group" aria-label="重复周期">
            <span className="d1-repeat-label">
              <Icon name="repeat" size={14} />
              <span>重复</span>
            </span>
            <div className="d1-repeat-chips">
              {(
                [
                  [null, "不重复"],
                  ["daily", "每天"],
                  ["weekly", "每周"],
                ] as const
              ).map(([rule, label]) => (
                <button
                  key={label}
                  type="button"
                  className={`d1-repeat-chip${repeatRule === rule ? " is-active" : ""}`}
                  disabled={busy}
                  aria-pressed={repeatRule === rule}
                  onClick={() => setRepeatRule(rule)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="d1-journal-bar">
          <div className="d1-journal-bar-left">
            {kind === "todo" && (
              <span className={`d1-date-chip-wrap${due ? " has-date" : ""}`}>
                <button
                  type="button"
                  className="d1-date-chip"
                  disabled={busy}
                  aria-label={
                    due
                      ? `计划日期：${formatShortDueLabel(due, today)}，点击修改`
                      : "选择计划日期"
                  }
                  aria-haspopup="dialog"
                  aria-expanded={calOpen}
                  onClick={() => {
                    setCalMonth((due || today).slice(0, 7));
                    setCalOpen(true);
                  }}
                >
                  <Icon name="calendar" size={16} />
                  <span>
                    {due ? formatShortDueLabel(due, today) : "选择日期"}
                  </span>
                </button>
                {due && !busy && (
                  <button
                    type="button"
                    className="d1-date-chip-clear"
                    aria-label="清除日期"
                    title="清除日期"
                    onClick={() => setDue("")}
                  >
                    ×
                  </button>
                )}
              </span>
            )}
            <small
              id="memo-length"
              role="status"
              className={
                overLimit ? "d1-journal-count is-over" : "d1-journal-count"
              }
            >
              {recordLength(content)}/{RECORD_LIMIT}
            </small>
          </div>
          <div className="d1-journal-bar-right">
            <Button
              className="d1-journal-save"
              disabled={busy || needsChoice || !content.trim() || overLimit}
            >
              {busy ? "保存中…" : editing ? "保存修改" : "保存"}
            </Button>
          </div>
        </div>
        {error && <p role="alert">{error}</p>}
      </form>

      {calOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setCalOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label="选择计划日期"
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      setDue(today);
                      setCalOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {due && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        setDue("");
                        setCalOpen(false);
                      }}
                    >
                      清除
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setCalOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              <CalendarSheet
                month={calMonth}
                selected={due || undefined}
                today={today}
                onMonthChange={setCalMonth}
                onSelect={(day) => {
                  setDue(day);
                  setCalOpen(false);
                }}
              />
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
