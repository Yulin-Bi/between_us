import { useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { DateFilterButton } from "../../components/calendar-picker";
import {
  beijingDateKey,
  friendlyDateLabel,
  groupByDate,
} from "../../lib/date-groups";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { FeatureRow, PageHeader } from "../../components/page-primitives";
import { useApp } from "../../app/provider";
import {
  useCompletedTodoCount,
  usePersonalActiveDays,
  usePersonalItems,
} from "./service";
import { useAdvice, markAdviceRead, acceptAdvice } from "../insights/advice";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import {
  AdviceFeedback,
  AdvicePlaybookSummary,
} from "../insights/feedback";
import { requireClient } from "../../lib/api";
/** 24 小时内截止的待办（本地提醒用）。 */
function useDueTodos() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["due-todos", user],
    enabled: !!user,
    refetchInterval: 60000,
    queryFn: async () => {
      const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString();
      const now = new Date().toISOString();
      const { data } = await requireClient()
        .from("personal_items")
        .select("id,content,due_at")
        .eq("owner_id", user!)
        .eq("kind", "todo")
        .is("completed_at", null)
        .not("due_at", "is", null)
        .lte("due_at", tomorrow)
        .gte("due_at", now);
      return (data ?? []) as {
        id: string;
        content: string;
        due_at: string;
      }[];
    },
  });
}
/** Mango 建议轮播：欢迎卡 + 关系建议 + 截止提醒，滑动或点箭头切换。 */
function SuggestionCarousel({
  welcomeVisible,
  onWelcomeAdd,
  onWelcomeDismiss,
  welcomeBusy,
  onCompleteTodo,
  spaceName,
}: {
  welcomeVisible: boolean;
  onWelcomeAdd: () => Promise<void>;
  onWelcomeDismiss: () => void;
  welcomeBusy: boolean;
  onCompleteTodo: (id: string) => Promise<void>;
  spaceName: (rid: string) => string;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const advice = useAdvice();
  const dueTodos = useDueTodos();
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [index, setIndex] = useState(0);
  const track = useRef<HTMLDivElement>(null);
  const adviceItems = (advice.data ?? []).filter(
    (a) => !dismissed.has(a.id) && !a.is_read,
  );
  const dueItems = (dueTodos.data ?? []).filter(
    (d) => !dismissed.has("due-" + d.id),
  );
  const total = (welcomeVisible ? 1 : 0) + adviceItems.length + dueItems.length;
  if (total === 0) return null;
  const goTo = (i: number) => {
    const el = track.current;
    if (!el) return;
    const clamped = Math.min(Math.max(i, 0), total - 1);
    const slides = el.querySelectorAll(".advice-carousel-slide");
    const target = slides[clamped] as HTMLElement | undefined;
    if (target) el.scrollTo({ left: target.offsetLeft, behavior: "smooth" });
    setIndex(clamped);
  };
  const dismiss = (key: string, adviceId?: string) => {
    setDismissed((prev) => new Set(prev).add(key));
    if (adviceId)
      void markAdviceRead(adviceId)
        .then(() =>
          queryClient.invalidateQueries({ queryKey: ["relationship-advice"] }),
        )
        .catch(() => {});
  };
  const accept = (id: string) => {
    setDismissed((prev) => new Set(prev).add(id));
    void acceptAdvice(id)
      .then(() =>
        queryClient.invalidateQueries({ queryKey: ["relationship-advice"] }),
      )
      .catch(() => {});
  };
  return (
    <section>
      <div className="section-heading">
        <h2>来自关系空间</h2>
        {total > 1 && (
          <div className="advice-carousel-nav">
            <button
              type="button"
              aria-label="上一张"
              onClick={() => goTo(index - 1)}
              disabled={index === 0}
            >
              <Icon name="back" size={16} />
            </button>
            <span>
              {index + 1} / {total}
            </span>
            <button
              type="button"
              aria-label="下一张"
              onClick={() => goTo(index + 1)}
              disabled={index === total - 1}
            >
              <Icon name="next" size={16} />
            </button>
          </div>
        )}
      </div>
      <div
        className="advice-carousel-track"
        ref={track}
        onScroll={() => {
          const el = track.current;
          if (!el) return;
          const slides = Array.from(
            el.querySelectorAll(".advice-carousel-slide"),
          ) as HTMLElement[];
          let current = 0;
          let best = Infinity;
          slides.forEach((slide, i) => {
            const distance = Math.abs(slide.offsetLeft - el.scrollLeft);
            if (distance < best) {
              best = distance;
              current = i;
            }
          });
          setIndex(current);
        }}
      >
        {welcomeVisible && (
          <div className="advice-carousel-slide">
            <section className="dogcat-welcome-suggestion">
              <div className="dogcat-welcome-source">
                <Icon name="agent" size={16} /> 来自 Mango
              </div>
              <div className="dogcat-welcome-inner">
                <div className="dogcat-welcome-copy">
                  <h2>欢迎来到 Mango 的知间APP</h2>
                  <p>希望你在这里收获温暖和成长。</p>
                </div>
                <img
                  src="/assets/dogcat/dogcat-v15/moods/dogcat-happy.webp"
                  width={72}
                  height={72}
                  alt=""
                />
              </div>
              <div className="dogcat-welcome-actions">
                <Button
                  disabled={welcomeBusy}
                  onClick={() => void onWelcomeAdd()}
                >
                  <Icon name="plus" size={16} />{" "}
                  {welcomeBusy ? "正在加入…" : "加入待办"}
                </Button>
                <Button
                  variant="outline"
                  disabled={welcomeBusy}
                  onClick={onWelcomeDismiss}
                >
                  暂不需要
                </Button>
              </div>
            </section>
          </div>
        )}
        {adviceItems.map((item) => (
          <div className="advice-carousel-slide" key={item.id}>
            <section className="dogcat-welcome-suggestion">
              <div className="dogcat-welcome-source">
                <Icon name="agent" size={16} /> 来自
                {spaceName(item.relationship_id)}
              </div>
              <div className="dogcat-welcome-inner">
                <div className="dogcat-welcome-copy">
                  <h2>{item.title || "一个小建议"}</h2>
                  <p>{item.advice}</p>
                </div>
                <img
                  src="/assets/dogcat/dogcat-v15/moods/dogcat-happy.webp"
                  width={64}
                  height={64}
                  alt=""
                />
              </div>
              <div className="dogcat-welcome-actions">
                <Button disabled={busy} onClick={() => accept(item.id)}>
                  <Icon name="plus" size={16} /> 加入建议
                </Button>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => dismiss(item.id, item.id)}
                >
                  暂不需要
                </Button>
              </div>
            </section>
          </div>
        ))}
        {dueItems.map((item) => (
          <div className="advice-carousel-slide" key={"due-" + item.id}>
            <section className="dogcat-welcome-suggestion">
              <div className="dogcat-welcome-source">
                <Icon name="agent" size={16} /> 来自 Mango
              </div>
              <div className="dogcat-welcome-inner">
                <div className="dogcat-welcome-copy">
                  <h2>这件事情马上就要截止了哦</h2>
                  <p>
                    {item.content}
                    {item.due_at
                      ? " · " +
                        new Date(item.due_at).toLocaleDateString("zh-CN")
                      : ""}
                  </p>
                </div>
                <img
                  src="/assets/dogcat/dogcat-v15/moods/dogcat-happy.webp"
                  width={64}
                  height={64}
                  alt=""
                />
              </div>
              <div className="dogcat-welcome-actions">
                <Button
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      await onCompleteTodo(item.id);
                      dismiss("due-" + item.id);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <Icon name="check" size={16} /> 立即完成
                </Button>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => navigate("/memo/edit/" + item.id)}
                >
                  调整时间
                </Button>
              </div>
            </section>
          </div>
        ))}
      </div>
    </section>
  );
}
export function PersonalHub() {
  const confirm = useConfirm();
  const { user } = useApp();
  const welcomeKey = `zhijian-welcome-suggestion-${user ?? "anonymous"}`;
  const [welcomeVisible, setWelcomeVisible] = useState(() => {
    try {
      return localStorage.getItem(welcomeKey) !== "hidden";
    } catch {
      return true;
    }
  });
  const hideWelcome = () => {
    try {
      localStorage.setItem(welcomeKey, "hidden");
    } catch {
      /* The welcome prompt remains usable. */
    }
    setWelcomeVisible(false);
  };
  const [welcomeBusy, setWelcomeBusy] = useState(false);
  const [welcomeError, setWelcomeError] = useState("");
  const [params, setParams] = useSearchParams();
  const selected = params.get("filter");
  const filter =
    selected === "memo" || selected === "advice" ? selected : "todo";
  const [showCompleted, setShowCompleted] = useState(false);
  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const [calMonth, setCalMonth] = useState("");
  const [calOpen, setCalOpen] = useState(false);
  const query = usePersonalItems(filter === "advice" ? "todo" : filter, {
    completed: filter === "todo" ? "open" : "all",
    selectedDate: filter === "advice" ? undefined : selectedDate,
    enabled: filter !== "advice",
  });
  const completedTodos = usePersonalItems("todo", {
    completed: "done",
    selectedDate,
    enabled: filter === "todo" && showCompleted,
  });
  const completedTodoCount = useCompletedTodoCount(selectedDate).data ?? 0;
  const personalActiveDays = usePersonalActiveDays(
    filter === "memo" ? "memo" : "todo",
    calMonth,
    filter !== "advice" && calOpen,
  );
  const sortedItems = query.items;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const advice = useAdvice();
  const spaces = useSpaces();
  const spaceName = (rid: string) =>
    (spaces.spaces ?? []).find((s) => s.id === rid)?.name ?? "关系空间";
  const adviceList = (advice.data ?? []).filter((a) => a.accepted);
  const adviceActiveDays = new Set(
    adviceList.map((a) => beijingDateKey(a.created_at)),
  );
  const visibleAdvice = selectedDate
    ? adviceList.filter((a) => beijingDateKey(a.created_at) === selectedDate)
    : adviceList;
  const activeCalendarDays =
    filter === "advice" ? adviceActiveDays : personalActiveDays.data;
  const loadingCalendarDays =
    filter === "advice" ? advice.isLoading : personalActiveDays.isLoading;
  return (
    <div className="personal-hub">
      <PageHeader
        kicker="PERSONAL · PRIVATE"
        title="个人备忘"
        intro="记录事实、随记和待办。"
      />
      <SuggestionCarousel
        welcomeVisible={welcomeVisible}
        onWelcomeAdd={async () => {
          setWelcomeBusy(true);
          setWelcomeError("");
          try {
            await query.save(
              {
                kind: "todo",
                content:
                  "欢迎来到 Mango 的知间APP，希望你在这里收获温暖和成长。",
                due_at: null,
                completed_at: null,
              },
              crypto.randomUUID(),
              false,
            );
            hideWelcome();
          } catch {
            setWelcomeError("加入待办失败，请稍后重试。");
          } finally {
            setWelcomeBusy(false);
          }
        }}
        onWelcomeDismiss={hideWelcome}
        welcomeBusy={welcomeBusy}
        onCompleteTodo={async (id) => {
          const item = query.items.find((i) => i.id === id);
          if (item) {
            await query.save(
              { ...item, completed_at: new Date().toISOString() },
              id,
              true,
            );
          }
        }}
        spaceName={spaceName}
      />
      {welcomeError && <p role="alert">{welcomeError}</p>}
      <div className="section-heading">
        <h2>我的记录</h2>
        <div className="heading-right-actions">
          <DateFilterButton
            value={selectedDate}
            onChange={setSelectedDate}
            activeDays={activeCalendarDays}
            loadingDays={loadingCalendarDays}
            onMonthChange={setCalMonth}
            onOpenChange={setCalOpen}
          />
          <Button asChild>
            <Link
              aria-label="新建"
              to={"/memo/new?kind=" + (filter === "memo" ? "memo" : "todo")}
            >
              <Icon name="plus" size={16} />
              新建
            </Link>
          </Button>
        </div>
      </div>
      <div className="segmented" aria-label="筛选个人记录">
        {(
          [
            ["todo", "待办"],
            ["advice", "空间建议"],
            ["memo", "随记"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            aria-pressed={filter === key}
            onClick={() => setParams({ filter: key })}
          >
            {label}
          </button>
        ))}
      </div>
      {query.isLoading && filter !== "advice" && (
        <Loading label="正在读取个人记录" />
      )}
      {query.error && filter !== "advice" && (
        <p role="alert">
          {query.error.message}
          <button className="text-action" onClick={() => void query.refetch()}>
            重新加载
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {filter === "advice" ? (
        advice.isLoading ? (
          <Loading label="正在读取建议" />
        ) : !visibleAdvice.length ? (
          <div className="journal-empty">
            <BrandIllustration name="empty-notes" />
            <h2>
              {selectedDate
                ? `${friendlyDateLabel(selectedDate)}没有空间建议`
                : "还没有建议"}
            </h2>
            <p>
              {selectedDate
                ? "可以切换其他有小圆点的日期，或查看全部建议。"
                : "开启关系建议后，Mango 会在这里给你温和的提示。"}
            </p>
          </div>
        ) : (
          <div className="space-advice-list">
            <AdvicePlaybookSummary
              relationshipIds={visibleAdvice.map((i) => i.relationship_id)}
              spaceName={spaceName}
            />
            {visibleAdvice.map((item) => (
              <article className="space-advice-card" key={item.id}>
                <header>
                  <span>
                    <Icon name="agent" size={16} />
                    {spaceName(item.relationship_id)}
                  </span>
                  <time dateTime={item.created_at}>
                    {new Date(item.created_at).toLocaleDateString("zh-CN", {
                      timeZone: "Asia/Shanghai",
                    })}
                  </time>
                </header>
                <h3>{item.title || "一个小建议"}</h3>
                <p className="space-advice-content">{item.advice}</p>
                <AdviceFeedback
                  adviceId={item.id}
                  relationshipId={item.relationship_id}
                  suggestionText={item.advice}
                  appliedRuleIds={item.applied_rule_ids}
                />
              </article>
            ))}
          </div>
        )
      ) : !query.isLoading && !query.error && !sortedItems.length ? (
        <div className="journal-empty">
          <BrandIllustration name="empty-notes" />
          <h2>
            {selectedDate
              ? `${friendlyDateLabel(selectedDate)}没有${filter === "memo" ? "随记" : "未完成待办"}`
              : filter === "todo" && completedTodoCount > 0
                ? "待办都完成啦"
                : "这里还是空的"}
          </h2>
          <p>
            {selectedDate
              ? "可以切换其他有小圆点的日期，或查看全部记录。"
              : filter === "todo" && completedTodoCount > 0
                ? "当前没有未完成的待办，下面可以展开查看已完成记录。"
                : "记录还没开始，点右上角「＋新建」即可。"}
          </p>
        </div>
      ) : (
        !!sortedItems.length &&
        (filter === "memo" ? (
          <div className="personal-list">
            {groupByDate(sortedItems).map((group) => (
              <section className="date-group-section" key={group.key}>
                <div className="date-group-heading">
                  <span>{group.label}</span>
                </div>
                {group.items.map((item) => (
                  <article
                    className="personal-record"
                    key={item.id}
                    data-kind={item.kind}
                  >
                    <div className="personal-record-main">
                      <Icon name="notes" />
                      <div className="personal-record-body">
                        <p>{item.content}</p>
                        <small>
                          随记 ·{" "}
                          {new Date(item.created_at).toLocaleTimeString(
                            "zh-CN",
                            { hour: "2-digit", minute: "2-digit" },
                          )}
                        </small>
                      </div>
                    </div>
                    <div className="personal-record-actions">
                      <Link
                        aria-label="编辑"
                        className="personal-icon-btn"
                        to={"/memo/edit/" + item.id}
                      >
                        <Icon name="pencil" size={16} />
                      </Link>
                      <button
                        type="button"
                        aria-label="删除"
                        className="personal-icon-btn"
                        disabled={busy}
                        onClick={async () => {
                          if (
                            !(await confirm(
                              "删除后无法恢复。",
                              "删除这条个人记录？",
                            ))
                          )
                            return;
                          setBusy(true);
                          try {
                            await query.remove(item.id);
                          } catch {
                            setError("删除失败，请重试");
                          } finally {
                            setBusy(false);
                          }
                        }}
                      >
                        <Icon name="trash" size={16} />
                      </button>
                    </div>
                  </article>
                ))}
              </section>
            ))}
          </div>
        ) : (
          <div className="personal-list">
            {sortedItems.map((item) => (
              <article
                className="personal-record"
                key={item.id}
                data-kind={item.kind}
              >
                <div className="personal-record-main">
                  {item.kind === "todo" ? (
                    <input
                      type="checkbox"
                      aria-label={`完成待办：${item.content}`}
                      checked={!!item.completed_at}
                      disabled={busy}
                      onChange={async () => {
                        setBusy(true);
                        try {
                          await query.save(
                            {
                              ...item,
                              completed_at: item.completed_at
                                ? null
                                : new Date().toISOString(),
                            },
                            item.id,
                            true,
                          );
                        } catch {
                          setError("更新失败，请重试");
                        } finally {
                          setBusy(false);
                        }
                      }}
                    />
                  ) : (
                    <Icon name="notes" />
                  )}
                  <div className="personal-record-body">
                    <p className={item.completed_at ? "is-complete" : ""}>
                      {item.content}
                    </p>
                    <small>
                      {item.kind === "todo" ? "待办" : "随记"}
                      {item.due_at
                        ? " · " +
                          new Date(item.due_at).toLocaleDateString("zh-CN")
                        : ""}
                      {item.completed_at ? " · 已完成" : ""}
                    </small>
                  </div>
                </div>
                <div className="personal-record-actions">
                  <Link
                    aria-label="编辑"
                    className="personal-icon-btn"
                    to={"/memo/edit/" + item.id}
                  >
                    <Icon name="pencil" size={16} />
                  </Link>
                  <button
                    type="button"
                    aria-label="删除"
                    className="personal-icon-btn"
                    disabled={busy}
                    onClick={async () => {
                      if (
                        !(await confirm(
                          "删除后无法恢复。",
                          "删除这条个人记录？",
                        ))
                      )
                        return;
                      setBusy(true);
                      try {
                        await query.remove(item.id);
                      } catch {
                        setError("删除失败，请重试");
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    <Icon name="trash" size={16} />
                  </button>
                </div>
              </article>
            ))}
          </div>
        ))
      )}
      {query.hasNextPage && filter !== "advice" && (
        <div className="list-load-more">
          <Button
            variant="outline"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? "正在加载…" : "加载更多"}
          </Button>
        </div>
      )}
      {filter === "todo" && completedTodoCount > 0 && (
        <section className="completed-todos-drawer">
          <button
            type="button"
            className="completed-todos-toggle"
            aria-expanded={showCompleted}
            onClick={() => setShowCompleted((prev) => !prev)}
          >
            <span>已完成（{completedTodoCount}）</span>
            <span
              className={`completed-todos-chevron${showCompleted ? " is-open" : ""}`}
              aria-hidden="true"
            >
              <Icon name="next" size={16} />
            </span>
          </button>
          {showCompleted && (
            <div className="completed-todos-body">
              {completedTodos.isLoading && (
                <Loading label="正在读取已完成待办" />
              )}
              <div className="personal-list">
                {completedTodos.items.map((item) => (
                  <article
                    className="personal-record is-completed-row"
                    key={item.id}
                    data-kind={item.kind}
                  >
                    <div className="personal-record-main">
                      <input
                        type="checkbox"
                        aria-label={`恢复待办：${item.content}`}
                        checked
                        disabled={busy}
                        onChange={async () => {
                          setBusy(true);
                          try {
                            await query.save(
                              { ...item, completed_at: null },
                              item.id,
                              true,
                            );
                          } catch {
                            setError("更新失败，请重试");
                          } finally {
                            setBusy(false);
                          }
                        }}
                      />
                      <div className="personal-record-body">
                        <p className="is-complete">{item.content}</p>
                        <small>
                          已完成
                          {item.completed_at
                            ? " · " +
                              new Date(item.completed_at).toLocaleDateString(
                                "zh-CN",
                              )
                            : ""}
                        </small>
                      </div>
                    </div>
                    <div className="personal-record-actions">
                      <Link
                        aria-label="编辑"
                        className="personal-icon-btn"
                        to={"/memo/edit/" + item.id}
                      >
                        <Icon name="pencil" size={16} />
                      </Link>
                      <button
                        type="button"
                        aria-label="删除"
                        className="personal-icon-btn"
                        disabled={busy}
                        onClick={async () => {
                          if (
                            !(await confirm(
                              "删除后无法恢复。",
                              "删除这条已完成待办？",
                            ))
                          )
                            return;
                          setBusy(true);
                          try {
                            await query.remove(item.id);
                          } catch {
                            setError("删除失败，请重试");
                          } finally {
                            setBusy(false);
                          }
                        }}
                      >
                        <Icon name="trash" size={16} />
                      </button>
                    </div>
                  </article>
                ))}
              </div>
              {completedTodos.hasNextPage && (
                <div className="list-load-more">
                  <Button
                    variant="outline"
                    disabled={completedTodos.isFetchingNextPage}
                    onClick={() => void completedTodos.fetchNextPage()}
                  >
                    {completedTodos.isFetchingNextPage
                      ? "正在加载…"
                      : "加载更多已完成"}
                  </Button>
                </div>
              )}
            </div>
          )}
        </section>
      )}
      <FeatureRow
        to="/settings/reviews/memo"
        icon="notes"
        title="最近生活"
        description="回看自己留下的生活记录"
      />
    </div>
  );
}
