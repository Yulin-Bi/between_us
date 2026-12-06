import { DogcatScene, MoodSticker } from "../../components/brand/dogcat";
import { LetterStamp } from "../../components/brand/letter-stamp";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { BackLink, PageHeader } from "../../components/page-primitives";
import { useLetterFontReady } from "./letter-font";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { supabase } from "../../lib/client";
import { useAIPermissions, type InsightScope } from "../insights/service";
import {
  reviewSchema,
  useReviews,
  useLifeCalendar,
  type Review,
} from "./service";
import { dayKey, monthDays, monthOffset, monthShift } from "./dates";
const titles = { memo: "最近生活", emotion: "情绪回顾" };
export function ReviewEntrypoints() {
  return (
    <section className="review-entrypoints" aria-label="我的生活">
      <div className="review-entry-pair">
        {(["memo", "emotion"] as const).map((scope) => (
          <Link
            className={"review-door review-door-" + scope}
            key={scope}
            to={"/settings/reviews/" + scope}
          >
            <small className="review-eyebrow">
              {scope === "memo" ? "LIFE NOTES" : "FEELINGS"}
            </small>
            <strong>{titles[scope]}</strong>
            <small>
              {scope === "memo"
                ? "这一周，留下了哪些小事？"
                : "听听这段时间的自己。"}
            </small>
            <DogcatScene name={scope === "emotion" ? "emotion" : "life"} />
            <span className="entry-action">
              {scope === "memo" ? "查看回顾" : "回看心情"}{" "}
              <Icon name="next" size={16} />
            </span>
          </Link>
        ))}
      </div>
      <Link className="calendar-door" to="/settings/calendar">
        <span>
          <small className="review-eyebrow">MY LITTLE DAYS</small>
          <strong>生活日历</strong>
          <small>收藏每一个平常的日子。</small>
          <span className="entry-action">
            打开日历 <Icon name="next" size={16} />
          </span>
        </span>
        <DogcatScene name="calendar" />
      </Link>
    </section>
  );
}
function ReviewPostcard({ review }: { review: Review }) {
  return (
    <article
      className={`review-postcard review-postcard-${review.scope} first-letter`}
      aria-label="来自狗猫的回顾来信"
    >
      <header className="first-letter-letterhead">
        <span>A LETTER FROM DOGCAT</span>
        <time dateTime={review.created_at}>
          {dayKey(review.created_at).replaceAll("-", " / ")}
        </time>
      </header>
      <LetterStamp
        kind={review.scope === "emotion" ? "emotion" : "life"}
        stableId={review.id}
      />
      <div className="first-letter-body">
        <h2>{review.title}</h2>
        <p className="review-summary">{review.summary}</p>
        <p className="first-letter-note">{review.advice}</p>
      </div>
      <footer className="first-letter-ending">
        <span className="first-letter-meta">
          {dayKey(review.period_start)} — {dayKey(review.period_end)} ·{" "}
          {review.source_count} 条记录
        </span>
        <span className="dc-review-sign">
          <span>你的狗猫</span>
          <MoodSticker
            mood={review.scope === "emotion" ? "想念" : "开心"}
            decorative
          />
        </span>
      </footer>
    </article>
  );
}
/** 固定的产品欢迎来信，不是 AI 回顾，不上传私人笔记，也不会写入个人回顾表。 */
const welcomeLetters = {
  memo: {
    eyebrow: "A LETTER FROM DOGCAT",
    title: "再忙，也要留一点时间给自己",
    body: "欢迎来到知间。往后的日子可能会很忙，但希望你偶尔也能停下来，喝口水、伸个懒腰，照顾好自己的身体和心情。你做过的每一件小事，都值得被看见。",
    note: "等你慢慢记录生活，狗猫会在你允许时帮你回顾那些努力过的瞬间，也提醒你：不必每天都做到满分。",
  },
  emotion: {
    eyebrow: "A LETTER FROM DOGCAT",
    title: "每一种心情，都有它的位置",
    body: "欢迎来到知间。开心的时候，可以尽情收藏快乐；难过的时候，也不用急着振作。所有真实的感受，都值得被温柔地记录。",
    note: "狗猫会陪你慢慢回看走过的心情。这里不用给情绪打分，只要允许自己做自己。",
  },
} as const;
/**
 * A non-generated welcome letter. Unlike the generated review postcard, this
 * follows the original v15 paper-envelope treatment with the IP sign-off in
 * the lower-right corner of the *same* sheet.
 */
function WelcomeLetter({
  scope,
  joined,
}: {
  scope: "memo" | "emotion";
  joined: string;
}) {
  const letter = welcomeLetters[scope];
  return (
    <article
      className={`review-postcard review-postcard-${scope} first-letter`}
      aria-label={`${titles[scope]} · 来自狗猫的第一封信`}
    >
      <header className="first-letter-letterhead">
        <span>{letter.eyebrow}</span>
        <time dateTime={joined}>{dayKey(joined).replaceAll("-", " / ")}</time>
      </header>
      <LetterStamp
        kind="welcome"
        stableId={`welcome-${scope}-${joined.slice(0, 10)}`}
      />
      <div className="first-letter-body">
        <h2>{letter.title}</h2>
        <p className="review-summary">{letter.body}</p>
        <p className="first-letter-note">{letter.note}</p>
      </div>
      <footer className="first-letter-ending">
        <span className="dc-review-sign">
          <span>你的狗猫</span>
          <MoodSticker
            mood={scope === "emotion" ? "想念" : "开心"}
            decorative
          />
        </span>
      </footer>
    </article>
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
    if (!supabase) return;
    let live = true;
    void supabase.auth.getUser().then(({ data }) => {
      if (live && data.user?.created_at) setJoinedDate(data.user.created_at);
    });
    return () => {
      live = false;
    };
  }, [user]);
  const permissions = useAIPermissions();
  const permission = permissions.data?.find((p) => p.scope === scope);
  const query = useReviews(scope);
  const selected = useQuery({
    queryKey: ["personal-reviews", user, scope, "selected", selectedId],
    enabled: !!selectedId && !isWelcomeLetter,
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
    enabled: !!permission?.auto_enabled,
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
      : selected.data
    : reviews[0];
  if (routeScope !== "memo" && routeScope !== "emotion")
    return <p>没有这个回顾入口。</p>;
  return (
    <div className="reviews-page">
      <BackLink to="/settings" label="我的" />
      <PageHeader
        kicker={scope === "memo" ? "LIFE NOTES" : "FEELINGS"}
        title={titles[scope]}
        actionPlacement="heading"
        action={
          <Link className="text-action heading-pill-action" to="/settings/calendar">
            <Icon name="calendar" size={16} />
            日历
          </Link>
        }
        intro={
          scope === "emotion"
            ? "看见情绪的起伏，也给自己一点温柔。"
            : "把忙碌的日常，慢慢整理成自己的节奏。"
        }
      />
      {permission?.auto_enabled ? (
        <p className="review-schedule">
          {permission.next_run_at
            ? `下一封信预计于 ${dayKey(permission.next_run_at)} 到来（北京时间）`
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
        letterFontReady ? (
          <WelcomeLetter scope={scope} joined={joinedDate} />
        ) : (
          <Loading label="正在展开信纸" />
        )
      ) : review && (permission?.enabled) ? (
        letterFontReady ? (
          <ReviewPostcard review={review} />
        ) : (
          <Loading label="正在展开信纸" />
        )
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
        <h2>往期来信</h2>
        <button
          type="button"
          className="review-history-row"
          aria-current={isWelcomeLetter ? "true" : undefined}
          onClick={() => setParams({ review: "welcome" }, { replace: true })}
        >
          <time>{dayKey(joinedDate)}</time>
          <span>来自狗猫 · 初次见面</span>
          <Icon name="next" size={16} />
        </button>
        {reviews.map((r) => (
          <button
            key={r.id}
            className="review-history-row"
            onClick={() => {
              setParams({ review: r.id }, { replace: true });
              window.scrollTo({ top: 0, behavior: "instant" });
            }}
          >
            <time>{dayKey(r.created_at)}</time>
            <span>{r.title}</span>
            <Icon name="next" size={16} />
          </button>
        ))}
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
  const [month, setMonth] = useState(today.slice(0, 7));
  const [selected, setSelected] = useState(today);
  const query = useLifeCalendar(month);
  const events = query.data ?? [];
  const days = monthDays(month);
  const dayEvents = events.filter((e) => e.day === selected);
  const navigate = (delta: number) => {
    const next = monthShift(month, delta);
    setMonth(next);
    setSelected(next === today.slice(0, 7) ? today : next + "-01");
  };
  return (
    <div className="life-calendar">
      <BackLink to="/settings" label="我的" />
      <PageHeader
        kicker="MY DAYS"
        title="生活日历"
        actionPlacement="heading"
        action={
          <button
            className="text-action heading-pill-action"
            onClick={() => {
              setMonth(today.slice(0, 7));
              setSelected(today);
            }}
          >
            今天
          </button>
        }
        intro="每一件小事，都有自己的位置。"
      />
      <div className="calendar-layout">
        <section className="calendar-sheet" aria-label="选择日期">
        <div className="calendar-toolbar">
          <button aria-label="上个月" onClick={() => navigate(-1)}>
            <Icon name="back" size={20} />
          </button>
          <h2>
            {Number(month.slice(0, 4))} 年 {Number(month.slice(5))} 月
          </h2>
          <button aria-label="下个月" onClick={() => navigate(1)}>
            <Icon name="next" size={20} />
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
        <div className="calendar-agenda">
          <header className="section-heading">
            <h2>
              {Number(selected.slice(5, 7))} 月 {Number(selected.slice(-2))} 日
            </h2>
            <span>{dayEvents.length} 项</span>
          </header>
          <p className="calendar-caption">
            北京时间 · 待办优先按计划日期，其他按记录日期。
          </p>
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
            <div className="calendar-empty">
              <p>这一天，还没有留下记录。</p>
              <Link className="text-action" to="/memo">
                去记一件小事 <Icon name="next" size={16} />
              </Link>
            </div>
          )}
          <div className="calendar-events">
            {dayEvents.map((event) => (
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
      </div>
    </div>
  );
}
