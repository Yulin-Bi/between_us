import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { usePersonalItems } from "../memo/service";
import { useQuery } from "@tanstack/react-query";
import { DogcatScene } from "../../components/brand/dogcat";
import { LetterSheet } from "../../components/brand/letter-sheet";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { TodoDayCard } from "../../components/todo-day-card";
import { CalendarSheet } from "../../components/calendar-picker";
import { useLetterFontReady } from "./letter-font";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { forOwner, isCurrentUser } from "../../lib/session-boundary";
import { supabase } from "../../lib/client";
import { useAIPermissions, type InsightScope } from "../insights/service";
import {
  reviewSchema,
  useReviews,
  useLifeCalendar,
  useLifeCalendarDay,
  type Review,
} from "./service";
import { dayKey } from "./dates";

const titles = { memo: "最近生活", emotion: "情绪回顾" };

function preparingReview(status: string | null | undefined) {
  return status === "pending" || status === "running";
}

export function formatReviewPeriod(
  start: string,
  end: string,
): string | undefined {
  const sDate = new Date(start);
  const eDate = new Date(end);
  if (!Number.isFinite(sDate.getTime()) || !Number.isFinite(eDate.getTime())) {
    return undefined;
  }
  const sKey = dayKey(sDate);
  const eKey = dayKey(eDate);
  const [sy, sm, sd] = sKey.split("-").map(Number);
  const [ey, em, ed] = eKey.split("-").map(Number);
  if (sKey === eKey) return `${sm}月${sd}日`;
  if (sy === ey) return `${sm}月${sd}日 – ${em}月${ed}日`;
  return `${sy}年${sm}月${sd}日 – ${ey}年${em}月${ed}日`;
}

function ReviewPostcard({ review }: { review: Review }) {
  const isEmotion = review.scope === "emotion";
  const periodLabel = formatReviewPeriod(review.period_start, review.period_end);
  return (
    <LetterSheet
      tone={isEmotion ? "emotion" : "life"}
      eyebrow={isEmotion ? "情绪来信" : "生活来信"}
      date={dayKey(review.created_at)}
      dateTime={review.created_at}
      stampKind={isEmotion ? "emotion" : "life"}
      stampId={review.id}
      title={review.title}
      meta={periodLabel}
      signature="你的狗猫"
      mood="自豪"
      ariaLabel="来自狗猫的回顾来信"
    >
      <p>{review.summary}</p>
      <p>{review.advice}</p>
    </LetterSheet>
  );
}

/** 固定的产品欢迎来信，不是 AI 回顾，不上传私人笔记，也不会写入个人回顾表。 */
const welcomeLetters = {
  memo: {
    eyebrow: "初次见面",
    title: "再忙，也要留一点时间给自己",
    body: "欢迎来到知间。往后的日子可能会很忙，但希望你偶尔也能停下来，喝口水、伸个懒腰，照顾好自己的身体和心情。你做过的每一件小事，都值得被看见。",
    note: "等你慢慢记录生活，狗猫会在你允许时帮你回顾那些努力过的瞬间，也提醒你：不必每天都做到满分。",
  },
  emotion: {
    eyebrow: "初次见面",
    title: "每一种心情，都有它的位置",
    body: "欢迎来到知间。开心的时候，可以尽情收藏快乐；难过的时候，也不用急着振作。所有真实的感受，都值得被温柔地记录。",
    note: "狗猫会陪你慢慢回看走过的心情。这里不用给情绪打分，只要允许自己做自己。",
  },
} as const;

function WelcomeLetter({
  scope,
  joined,
}: {
  scope: "memo" | "emotion";
  joined: string;
}) {
  const letter = welcomeLetters[scope];
  const isEmotion = scope === "emotion";
  return (
    <LetterSheet
      tone={isEmotion ? "emotion" : "life"}
      eyebrow={letter.eyebrow}
      date={dayKey(joined)}
      dateTime={joined}
      stampKind="welcome"
      stampId={`welcome-${scope}-${joined.slice(0, 10)}`}
      title={letter.title}
      meta="来自知间的第一封信"
      signature="你的狗猫"
      mood="自豪"
      ariaLabel={`${titles[scope]} · 来自狗猫的第一封信`}
    >
      <p>{letter.body}</p>
      <p>{letter.note}</p>
    </LetterSheet>
  );
}

export function ReviewsPage() {
  const { scope: routeScope } = useParams();
  const scope: InsightScope = routeScope === "emotion" ? "emotion" : "memo";
  const [params, setParams] = useSearchParams();
  const selectedId = params.get("review");
  const isWelcomeLetter = selectedId === "welcome";
  const letterFontReady = useLetterFontReady();
  const { user } = useApp();
  const [joinedDate, setJoinedDate] = useState(() => {
    try {
      const key = user ? `zhijian-first-letter-date:${user}` : "";
      const stored = key ? localStorage.getItem(key) : null;
      if (stored) return stored;
      const today = new Date().toISOString();
      if (key) localStorage.setItem(key, today);
      return today;
    } catch {
      return new Date().toISOString();
    }
  });
  useEffect(() => {
    if (!supabase || !user) return;
    let live = true;
    void supabase.auth.getUser().then(({ data }) => {
      if (live && data.user?.id === user && data.user.created_at)
        setJoinedDate(data.user.created_at);
    });
    return () => {
      live = false;
    };
  }, [user]);
  const permissions = useAIPermissions();
  const permission = permissions.isSuccess
    ? permissions.data.find((p) => p.scope === scope)
    : undefined;
  const query = useReviews(scope);
  const selected = useQuery({
    queryKey: ["personal-reviews", user, scope, "selected", selectedId],
    enabled: !!permission?.enabled && !!selectedId && !isWelcomeLetter,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.from("personal_reviews")
          .select(
            "id,scope,title,summary,advice,source_count,period_start,period_end,created_at",
          )
          .eq("id", selectedId!)
          .eq("scope", scope)
          .abortSignal(signal)
          .maybeSingle(),
      );
      if (error) throw Error("这封回顾暂时无法读取。");
      return data ? reviewSchema.parse(data) : null;
    },
  });
  const latestJob = useQuery<string | null>({
    queryKey: ["review-status", user, scope],
    enabled: !!permission?.auto_enabled,
    staleTime: 3 * 60_000,
    refetchInterval: (q) => preparingReview(q.state.data) ? 30_000 : false,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.from("review_jobs")
          .select("status")
          .eq("scope", scope)
          .order("created_at", { ascending: false })
          .limit(1)
          .abortSignal(signal),
      );
      if (error) throw Error("状态读取失败");
      const status = data?.[0]?.status;
      return typeof status === "string" ? status : null;
    },
  });
  const jobStatus = permission?.auto_enabled ? latestJob.data : undefined;
  const waiting = preparingReview(jobStatus);
  const pendingJob = useRef<{ owner: string; scope: InsightScope } | null>(null);
  const { isFetching, refetch } = query;
  useEffect(() => {
    if (waiting && user) {
      pendingJob.current = { owner: user, scope };
      return;
    }
    // A status poll can finish before an older list read. Wait for it to
    // settle, then refresh this account and scope exactly once.
    const pending = pendingJob.current;
    if (
      pending && pending.owner === user && pending.scope === scope &&
      jobStatus === "done" && isCurrentUser(user)
    ) {
      if (isFetching) return;
      pendingJob.current = null;
      void refetch({ cancelRefetch: false });
      return;
    }
    pendingJob.current = null;
  }, [waiting, user, scope, jobStatus, isFetching, refetch]);
  const reviews = permission?.enabled ? (query.data?.pages.flat() ?? []) : [];
  const review = selectedId
    ? isWelcomeLetter
      ? null
      : (reviews.find((r) => r.id === selectedId) ?? selected.data)
    : reviews[0];
  if (routeScope !== "memo" && routeScope !== "emotion")
    return <p>没有这个回顾入口。</p>;
  return (
    <div className="reviews-page">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <header className="page-heading">
        <h1>{titles[scope]}</h1>
        <Link className="text-action" to="/settings/calendar">
          <Icon name="calendar" size={18} />
          日历
        </Link>
      </header>
      {permissions.isError ? (
        <p role="alert" className="review-schedule">
          暂时无法读取回顾权限。
          <button
            className="text-action"
            disabled={permissions.isFetching}
            onClick={() => void permissions.refetch()}
          >
            重试读取权限
          </button>
        </p>
      ) : permissions.isPending ? (
        <p role="status" className="review-schedule">正在读取回顾权限…</p>
      ) : permission?.auto_enabled ? (
        <p className="review-schedule">
          {permission.next_run_at
            ? `下一封信预计于 ${dayKey(permission.next_run_at)} 到来`
            : "下一封信正在安排中"}
        </p>
      ) : (
        <p className="review-schedule">
          {"自动回顾尚未开启。"}
          <Link className="text-action" to="/settings/ai">
            设置自动回顾
          </Link>
        </p>
      )}
      {(query.isLoading || selected.isFetching) && (
        <Loading variant="detail" label="正在取回你的生活来信" />
      )}
      {(query.error || selected.error) && (
        <p role="alert">
          回顾读取失败。
          <button
            className="text-action"
            onClick={() => {
              if (query.error) void query.refetch();
              if (selected.error && selectedId && !isWelcomeLetter && permission?.enabled)
                void selected.refetch();
            }}
          >
            重试
          </button>
        </p>
      )}
      {jobStatus === "failed" && (
        <p role="status">
          上次整理暂未成功，下个周期会继续尝试；你的记录都还在。
        </p>
      )}
      {jobStatus === "skipped" && (
        <p role="status">
          这一期留下的记录还不多，狗猫先帮你留着，等记录更丰富时再一起写信给你。
        </p>
      )}
      {waiting && (
        <p role="status">你的回顾正在准备中，稍后回来就能看到。</p>
      )}
      {isWelcomeLetter ? (
        letterFontReady ? (
          <WelcomeLetter scope={scope} joined={joinedDate} />
        ) : (
          <Loading variant="detail" label="正在展开信纸" />
        )
      ) : review && permission?.enabled ? (
        letterFontReady ? (
          <ReviewPostcard review={review} />
        ) : (
          <Loading variant="detail" label="正在展开信纸" />
        )
      ) : (
        permissions.isSuccess &&
        !query.isLoading &&
        !selected.isFetching &&
        !query.error &&
        !selected.error && (
          <div className="review-empty">
            <DogcatScene name="letter" />
            <h2>{selectedId ? "这封回顾已不可用" : "下一封来信，正在路上"}</h2>
            {selectedId && <p>它可能已删除或不再有访问权限。</p>}
            {selectedId && (
              <button
                className="text-action"
                onClick={() => setParams({}, { replace: true })}
              >
                查看最新回顾
              </button>
            )}
          </div>
        )
      )}
      <section className="review-history">
        <div className="section-heading">
          <h2>往期来信</h2>
          {permissions.isSuccess && <small>{reviews.length + 1} 封信</small>}
        </div>
        <div className="d1-group">
          <button
            type="button"
            className="review-history-row"
            aria-current={isWelcomeLetter ? "true" : undefined}
            onClick={() => {
              setParams({ review: "welcome" }, { replace: true });
              window.scrollTo({ top: 0, behavior: "smooth" });
            }}
          >
            <time>{dayKey(joinedDate)}</time>
            <span>来自狗猫 · 初次见面</span>
            <Icon name="next" size={18} />
          </button>
          {reviews.map((r) => (
            <button
              key={r.id}
              type="button"
              className="review-history-row"
              aria-current={review?.id === r.id ? "true" : undefined}
              onClick={() => {
                setParams({ review: r.id }, { replace: true });
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
            >
              <time>{dayKey(r.created_at)}</time>
              <span>{r.title}</span>
              <Icon name="next" size={18} />
            </button>
          ))}
        </div>
        {permission?.enabled && query.hasNextPage && (
          <Button
            variant="ghost"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            更早的回顾
          </Button>
        )}
      </section>
      <Button asChild variant="outline" className="review-permission-button">
        <Link to="/settings/ai">管理自动回顾权限</Link>
      </Button>
    </div>
  );
}

const labels = {
  memo: "随记",
  todo: "待办",
  emotion: "心情记录",
  "memo-review": "生活回顾",
  "emotion-review": "情绪回顾",
};

export function LifeCalendar() {
  const { user } = useApp();
  const today = dayKey(new Date());
  const { toggleCompleted } = usePersonalItems("todo", { enabled: false });
  const [month, setMonth] = useState(today.slice(0, 7));
  const [selected, setSelected] = useState(today);
  const [toggleError, setToggleError] = useState("");
  const query = useLifeCalendar(month);
  const agenda = useLifeCalendarDay(selected);
  const markers = query.error ? undefined : query.data;
  const dayEvents = agenda.isRefetchError
    ? []
    : (agenda.data?.pages.flatMap((page) => page.items) ?? []);
  const dayError = agenda.isFetchNextPageError ? null : agenda.error;
  const selectDay = (day: string) => {
    setToggleError("");
    setSelected(day);
  };
  const navigate = (nextMonth: string) => {
    setMonth(nextMonth);
    selectDay(nextMonth === today.slice(0, 7) ? today : nextMonth + "-01");
  };
  const dayTodos = dayEvents
    .filter((e) => e.kind === "todo")
    .map((e) => ({
      id: e.id,
      content: e.title,
      completed_at: e.completed_at,
    }));
  const otherEvents = dayEvents.filter((e) => e.kind !== "todo");

  const handleToggleDayTodo = (todoId: string, nextDone: boolean) => {
    if (!user) return;
    setToggleError("");
    const previous = dayTodos.find((todo) => todo.id === todoId)?.completed_at;
    if (previous === undefined || !!previous === nextDone) return;
    void toggleCompleted(todoId, previous).catch((e) => {
      setToggleError(e instanceof Error ? e.message : "待办更新失败，已恢复原状态。");
    });
  };

  return (
    <div className="life-calendar">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <header className="page-heading">
        <h1>生活日历</h1>
        <button
          className="text-action"
          onClick={() => navigate(today.slice(0, 7))}
        >
          今天
        </button>
      </header>
      <div className="calendar-layout">
        <CalendarSheet
          month={month}
          selected={selected}
          today={today}
          loading={query.isLoading}
          onMonthChange={navigate}
          onSelect={selectDay}
          dayAriaLabel={(day) => {
            const count = markers?.[day]?.total;
            return `${day}${count ? `，${count} 项记录` : ""}`;
          }}
          renderDots={(day) => {
            const kinds = markers?.[day]?.kinds;
            if (!kinds) return null;
            return (
              <>
                {(kinds.includes("memo") ||
                  kinds.includes("todo") ||
                  kinds.includes("emotion")) && <i className="dot-record" />}
                {kinds.includes("memo-review") && <i className="dot-life" />}
                {kinds.includes("emotion-review") && <i className="dot-emotion" />}
              </>
            );
          }}
          legend={
            <div className="calendar-legend">
              <span>
                <i className="dot-record" />
                记录 / 待办
              </span>
              <span>
                <i className="dot-life" />
                生活回顾
              </span>
              <span>
                <i className="dot-emotion" />
                情绪回顾
              </span>
            </div>
          }
        />
        <div className="calendar-agenda">
          <header className="section-heading">
            <h2>
              {Number(selected.slice(5, 7))} 月 {Number(selected.slice(-2))} 日
            </h2>
            <span>{markers?.[selected]?.total ?? dayEvents.length} 项</span>
          </header>
          <p className="calendar-caption">
            待办优先按计划日期，其他按记录日期。
          </p>
          {(query.isLoading || agenda.isLoading) && (
            <Loading variant="list" label={query.isLoading ? "正在翻开这个月" : "正在读取当天记录"} />
          )}
          {(query.error || dayError || toggleError) && (
            <p role="alert">
              {toggleError || query.error?.message || dayError?.message}
              {(query.error || dayError) && (
                <button
                  className="text-action"
                  onClick={() => {
                    if (query.error) void query.refetch();
                    if (dayError) void agenda.refetch();
                  }}
                >
                  重试
                </button>
              )}
            </p>
          )}
          {query.isSuccess && agenda.isSuccess && !dayEvents.length && (
            <div className="calendar-empty d1-surface-card">
              <img
                className="d1-empty-art"
                src="/assets/dogcat/scenes-new/dogcat-empty-notes-light.webp"
                alt=""
                aria-hidden="true"
              />
              <p>这一天，还没有留下记录。</p>
              <Link className="text-action" to="/memo">
                去记一件小事 <Icon name="next" size={16} />
              </Link>
            </div>
          )}
          <div className="calendar-events">
            {dayTodos.length > 0 && (
              <TodoDayCard
                label="待办"
                items={dayTodos}
                onToggle={(id, nextDone) => void handleToggleDayTodo(id, nextDone)}
              />
            )}
            {otherEvents.map((event) => (
              <article
                key={event.kind + "-" + event.id}
                className={
                  event.kind.includes("review")
                    ? "calendar-event is-review"
                    : "calendar-event"
                }
              >
                <small>{labels[event.kind]}</small>
                <h3>{event.title}</h3>
                {event.detail && <p>{event.detail}</p>}
                {(event.kind === "memo-review" || event.kind === "emotion-review") && (
                  <Link
                    className="text-action"
                    to={"/settings/reviews/" + event.kind.split("-")[0] + "?review=" + event.id}
                  >
                    打开这封回顾 <Icon name="next" size={16} />
                  </Link>
                )}
              </article>
            ))}
            {agenda.isFetchNextPageError && (
              <p role="alert">{agenda.error.message}</p>
            )}
            {agenda.hasNextPage && (
              <Button
                variant="ghost"
                disabled={agenda.isFetching}
                onClick={() => void agenda.fetchNextPage()}
              >
                {agenda.isFetchNextPageError ? "重试" : "加载更多记录"}
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
