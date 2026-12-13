import { DogcatScene } from "../../components/brand/dogcat";
import { LetterSheet } from "../../components/brand/letter-sheet";
import {
  CrayonSnowScene,
  CrayonSunMoonScene,
  CrayonCloudStarScene,
} from "../../components/brand/crayon-fx";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { TodoDayCard } from "../../components/todo-day-card";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { useAIPermissions, type InsightScope } from "../insights/service";
import {
  reviewSchema,
  useReviews,
  useLifeCalendar,
  toggleCalendarTodo,
  type Review,
} from "./service";
import { dayKey, monthDays, monthOffset, monthShift } from "./dates";
const titles = { memo: "最近生活", emotion: "情绪回顾" };
export function ReviewEntrypoints() {
  return (
    <section className="review-entrypoints" aria-label="我的生活">
      <div className="d1-fused-grid">
        <Link
          className="d1-fused-card tone-blue is-minimal d1-sky-card d1-winter-sky-card"
          to="/settings/reviews/memo"
        >
          <CrayonSunMoonScene variant="fresh" ambient="snow" />
          <span className="d1-fused-copy">
            <strong className="d1-fused-title">{titles.memo}</strong>
          </span>
          <span className="d1-fused-cta">
            查看回顾 <Icon name="next" size={14} />
          </span>
        </Link>
        <Link
          className="d1-fused-card tone-blue is-minimal d1-sky-card d1-winter-sky-card"
          to="/settings/reviews/emotion"
        >
          <CrayonCloudStarScene variant="rose" ambient="snow" />
          <span className="d1-fused-copy">
            <strong className="d1-fused-title">{titles.emotion}</strong>
          </span>
          <span className="d1-fused-cta">
            回看心情 <Icon name="next" size={14} />
          </span>
        </Link>
      </div>
      <Link
        className="d1-fused-card tone-blue is-wide is-minimal d1-snow-card"
        to="/settings/calendar"
      >
        <CrayonSnowScene />
        <span className="d1-fused-copy">
          <strong className="d1-fused-title">生活日历</strong>
          <span className="d1-fused-cta" style={{ marginTop: 8 }}>
            打开日历 <Icon name="next" size={14} />
          </span>
        </span>
      </Link>
    </section>
  );
}
function formatPeriodRange(startIso: string, endIso: string): string {
  const s = dayKey(startIso);
  const e = dayKey(endIso);
  const sDot = s.replaceAll("-", ".");
  const eDot = e.replaceAll("-", ".");
  return s.slice(0, 4) === e.slice(0, 4)
    ? `${sDot}–${eDot.slice(5)}`
    : `${sDot}–${eDot}`;
}
function ReviewPostcard({ review }: { review: Review }) {
  const isEmotion = review.scope === "emotion";
  return (
    <LetterSheet
      tone={isEmotion ? "emotion" : "life"}
      eyebrow={isEmotion ? "情绪来信" : "生活来信"}
      date={dayKey(review.created_at)}
      dateTime={review.created_at}
      stampKind={isEmotion ? "emotion" : "life"}
      stampId={review.id}
      title={review.title}
      meta={`${formatPeriodRange(review.period_start, review.period_end)} · ${review.source_count} 条记录`}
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
/**
 * A non-generated welcome letter rendered on the unified artisanal stationery.
 */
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
  const { user } = useApp();
  const [joinedDate] = useState(() => {
    try {
      const stored = localStorage.getItem("zhijian-first-letter-date");
      if (stored) return stored;
      const today = new Date().toISOString();
      localStorage.setItem("zhijian-first-letter-date", today);
      return today;
    } catch {
      return new Date().toISOString();
    }
  });
  useEffect(() => {
    return;
  }, [user]);
  const permissions = useAIPermissions();
  const permission = permissions.data?.find((p) => p.scope === scope);
  const query = useReviews(scope);
  const selected = useQuery({
    queryKey: ["personal-reviews", user, scope, "selected", selectedId],
    enabled: false,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("personal_reviews")
        .select(
          "id,scope,title,summary,advice,source_count,period_start,period_end,created_at",
        )
        .eq("id", selectedId!)
        .eq("scope", scope)
        .maybeSingle();
      if (error) throw Error("这封回顾暂时无法读取。");
      return data ? reviewSchema.parse(data) : null;
    },
  });
  const latestJob = useQuery({
    queryKey: ["review-status", user, scope],
    enabled: false,
    refetchInterval: 30000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("review_jobs")
        .select("status,period_end")
        .eq("scope", scope)
        .order("created_at", { ascending: false })
        .limit(1);
      if (error) throw Error("状态读取失败");
      return data?.[0];
    },
  });
  const reviews = query.data?.pages.flat() ?? [];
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
          <Icon name="calendar" />
          日历
        </Link>
      </header>
      {(query.isLoading || selected.isFetching) && (
        <Loading label="正在取回你的生活来信" />
      )}
      {(query.error || selected.error) && (
        <p role="alert">
          回顾读取失败。
          <button
            className="text-action"
            onClick={() => {
              void query.refetch();
              if (selectedId) void selected.refetch();
            }}
          >
            重试
          </button>
        </p>
      )}
      {latestJob.data?.status === "skipped" && (
        <p className="review-status">
          上个周期没有新记录，知间没有生成重复回顾。
        </p>
      )}
      {latestJob.data?.status === "failed" && (
        <p role="status">
          上次整理暂未成功，下个周期会继续尝试；你的记录都还在。
        </p>
      )}
      {["pending", "running"].includes(latestJob.data?.status ?? "") && (
        <p role="status">你的回顾正在准备中，稍后回来就能看到。</p>
      )}
      {isWelcomeLetter ? (
        <WelcomeLetter scope={scope} joined={joinedDate} />
      ) : review && (permission?.enabled || true) ? (
        <ReviewPostcard review={review} />
      ) : (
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
          <small>{reviews.length + 1} 封信</small>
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
        {query.hasNextPage && (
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
  const today = dayKey(new Date());
  const cache = useQueryClient();
  const [month, setMonth] = useState(today.slice(0, 7));
  const [selected, setSelected] = useState(today);
  const query = useLifeCalendar(month);
  const events = query.data ?? [];
  const days = monthDays(month);
  const dayEvents = events.filter((e) => e.day === selected);
  const dayTodos = dayEvents
    .filter((e) => e.kind === "todo")
    .map((e) => ({
      id: e.rawId ?? e.id,
      content: e.title,
      completed_at: e.completed_at ?? (e.done ? e.day : null),
    }));
  const otherEvents = dayEvents.filter((e) => e.kind !== "todo");
  const navigate = (delta: number) => {
    const next = monthShift(month, delta);
    setMonth(next);
    setSelected(next === today.slice(0, 7) ? today : next + "-01");
  };
  const handleToggleDayTodo = (todoId: string, nextDone: boolean) => {
    toggleCalendarTodo(todoId, nextDone);
    void cache.invalidateQueries({ queryKey: ["life-calendar"] });
    void cache.invalidateQueries({ queryKey: ["personal-items"] });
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
          onClick={() => {
            setMonth(today.slice(0, 7));
            setSelected(today);
          }}
        >
          今天
        </button>
      </header>
      <section className="calendar-sheet" aria-label="选择日期">
        <div className="calendar-toolbar">
          <button aria-label="上个月" onClick={() => navigate(-1)}>
            <Icon name="back" size={19} />
          </button>
          <h2>
            {Number(month.slice(0, 4))} 年 {Number(month.slice(5))} 月
          </h2>
          <button aria-label="下个月" onClick={() => navigate(1)}>
            <Icon name="next" size={19} />
          </button>
        </div>
        <div className="calendar-week" aria-hidden="true">
          {"一二三四五六日".split("").map((d) => (
            <span key={d}>{d}</span>
          ))}
        </div>
        <div className="calendar-grid">
          {Array.from({ length: monthOffset(month) }, (_, i) => (
            <span key={"blank" + i} />
          ))}
          {days.map((day) => {
            const matching = events.filter((e) => e.day === day);
            const kinds = new Set(matching.map((e) => e.kind));
            return (
              <button
                key={day}
                aria-label={`${day}${matching.length ? `，${matching.length} 项记录` : ""}`}
                aria-pressed={day === selected}
                aria-current={day === today ? "date" : undefined}
                onClick={() => setSelected(day)}
              >
                <span>{Number(day.slice(-2))}</span>
                <span className="calendar-dots" aria-hidden="true">
                  {(kinds.has("memo") ||
                    kinds.has("todo") ||
                    kinds.has("emotion")) && <i className="dot-record" />}
                  {kinds.has("memo-review") && <i className="dot-life" />}
                  {kinds.has("emotion-review") && <i className="dot-emotion" />}
                </span>
              </button>
            );
          })}
        </div>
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
      </section>
      <header className="section-heading">
        <h2>
          {Number(selected.slice(5, 7))} 月 {Number(selected.slice(-2))} 日
        </h2>
        <span>{dayEvents.length} 项</span>
      </header>
      {query.isLoading && <Loading label="正在翻开这个月" />}
      {query.error && (
        <p role="alert">
          {query.error.message}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
      {!query.isLoading && !query.error && !dayEvents.length && (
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
            onToggle={handleToggleDayTodo}
          />
        )}
        {otherEvents.map((event) => (
          <article
            key={event.id}
            className={
              event.kind.includes("review")
                ? "calendar-event is-review"
                : "calendar-event"
            }
          >
            <small>
              {labels[event.kind]}
              {event.done ? " · 已完成" : ""}
            </small>
            <h3>{event.title}</h3>
            {event.detail && <p>{event.detail}</p>}
            {event.href && (
              <Link className="text-action" to={event.href}>
                打开这封回顾 <Icon name="next" size={16} />
              </Link>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}
