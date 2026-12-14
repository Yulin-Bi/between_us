import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { enqueueAgreementWrite } from "./agreement-queue";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { useAgendaClock } from "../negotiation/agenda";
import { useSpaces } from "../spaces/service";
import { BrandIllustration } from "../../components/brand/assets";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import {
  AgreementTodoCard,
  type AgreementRowItem,
} from "../../components/agreement-todo-card";

const PAGE_SIZE = 20;

const agreementSchema = z.object({
  id: z.uuid(),
  title: z.string(),
  origin: z.enum(["decision", "card", "negotiation"]),
  created_at: z.string(),
  mine: z.boolean().nullable(),
  peer: z.boolean().nullable(),
  done: z.boolean(),
  card_id: z.uuid().nullable(),
});

const pageSchema = z.object({
  items: z.array(agreementSchema),
  clock: z.string().nullable(),
  counts: z
    .object({ ongoing: z.number(), done: z.number(), negotiation: z.number() })
    .nullable(),
});

export type Agreement = z.infer<typeof agreementSchema>;
type Cursor = Pick<Agreement, "created_at" | "origin" | "id">;
type AgreementFilter = "ongoing" | "done" | "negotiation";

export function useSpaceAgreements(
  relationshipId: string,
  filter: AgreementFilter = "ongoing",
) {
  const { user } = useApp();
  const cache = useQueryClient();
  const [error, setError] = useState("");

  const query = useInfiniteQuery({
    queryKey: ["agreements-page", user, relationshipId, filter],
    enabled: !!user && !!relationshipId,
    staleTime: Infinity,
    refetchOnReconnect: false,
    initialPageParam: undefined as Cursor | undefined,
    queryFn: async ({ pageParam }) => {
      const { data, error: rpcError } = await requireClient().rpc(
        "list_relationship_agreements",
        {
          p_relationship: relationshipId,
          p_filter: filter,
          p_before_at: pageParam?.created_at,
          p_before_origin: pageParam?.origin,
          p_before_id: pageParam?.id,
          p_limit: PAGE_SIZE + 1,
        },
      );
      if (rpcError) throw Error("约定读取失败，请重试。");
      const { items, counts, clock } = pageSchema.parse(data);
      const visible = items.slice(0, PAGE_SIZE);
      const last = visible.at(-1);
      return {
        items: visible,
        clock,
        counts,
        next:
          items.length > PAGE_SIZE && last
            ? { created_at: last.created_at, origin: last.origin, id: last.id }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });

  useAgendaClock(
    user,
    relationshipId,
    "agreements",
    query.data?.pages[0]?.clock,
  );
  const allItems = useMemo(
    () => query.data?.pages.flatMap((page) => page.items) ?? [],
    [query.data],
  );
  const counts = query.data?.pages[0]?.counts ?? {
    ongoing: 0,
    done: 0,
    negotiation: 0,
  };
  const toggle = useCallback(
    async (item: AgreementRowItem) => {
      if (!user || item.origin === "negotiation" || item.mine === null)
        return false;
      setError("");
      const key = [user, relationshipId, item.origin, item.id].join(":");
      return enqueueAgreementWrite(
        key,
        async () => {
          // Recheck on dequeue: an older click may be waiting behind a slow write.
          const session = (await requireClient().auth.getSession()).data
            .session;
          if (session?.user.id !== user)
            throw Error("账号已切换，请重新打开约定。");
          if (item.origin === "card") {
            await invoke(
              "wish-cards",
              {
                action: "complete",
                cardId: item.card_id,
                done: !item.mine,
              },
              user,
            );
          } else {
            await invoke(
              "negotiation",
              {
                action: "task",
                taskId: item.id,
                status: item.mine ? "open" : "done",
              },
              user,
            );
          }
        },
        async (failure) => {
          setError(failure ? "更新未确认，已重新读取约定。请核对后重试。" : "");
          // Refresh all three tabs, including one opened while the write was in flight.
          void cache.invalidateQueries({ queryKey: ["space-summary", user] });
          void cache.invalidateQueries({ queryKey: ["shared-memory", user] });
          void cache.invalidateQueries({
            queryKey: ["shared-memory-overview", user],
          });
          await cache.invalidateQueries({
            queryKey: ["agreements-page", user, relationshipId],
          });
        },
      );
    },
    [cache, relationshipId, user],
  );
  return {
    allItems,
    counts,
    busy: false,
    error,
    loading: query.isLoading,
    queryError: query.error,
    hasNextPage: query.hasNextPage,
    isFetching: query.isFetching,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: query.fetchNextPage,
    refetch: query.refetch,
    toggle,
  };
}

type Spring = { x: number; v: number; t: number; k: number; c: number };

function clamp(v: number, min: number, max: number) {
  return Math.max(min, Math.min(max, v));
}

function stepSpring(s: Spring, dt: number) {
  const a = -s.k * (s.x - s.t) - s.c * s.v;
  s.v += a * dt;
  s.x += s.v * dt;
}

/** 轻量进度卡：仅存在进行中约定时展示；弹簧推进 + 夜间柔光，潜移默化鼓励完成。 */
function AgreementProgressCard({
  doneCount,
  totalCount,
}: {
  doneCount: number;
  totalCount: number;
}) {
  const open = Math.max(0, totalCount - doneCount);
  const targetPct =
    totalCount > 0 ? clamp((doneCount / totalCount) * 100, 0, 100) : 0;

  const [displayPct, setDisplayPct] = useState(() => Math.round(targetPct));
  const [glowBoost, setGlowBoost] = useState(false);

  const cardRef = useRef<HTMLDivElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);
  const springRef = useRef<Spring>({
    x: targetPct,
    v: 0,
    t: targetPct,
    k: 210,
    c: 23,
  });
  const prevTargetRef = useRef(targetPct);
  const rafRef = useRef(0);
  const lastNowRef = useRef(0);

  const paintBar = useCallback((pct: number) => {
    const safePct = clamp(pct, 0, 100);
    if (fillRef.current) {
      fillRef.current.style.width = `${safePct.toFixed(2)}%`;
    }
    if (cardRef.current) {
      cardRef.current.style.setProperty("--ap-pct", `${safePct.toFixed(1)}%`);
    }
    setDisplayPct(Math.round(safePct));
  }, []);

  useEffect(() => {
    paintBar(springRef.current.x);
    return () => {
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
    };
  }, [paintBar]);

  useEffect(() => {
    const grew = targetPct > prevTargetRef.current + 0.5;
    prevTargetRef.current = targetPct;

    let boostTimer: number | undefined;
    if (grew) {
      setGlowBoost(true);
      boostTimer = window.setTimeout(() => setGlowBoost(false), 720);
    }

    const reduce =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const s = springRef.current;
    s.t = targetPct;

    if (reduce) {
      s.x = targetPct;
      s.v = 0;
      paintBar(targetPct);
      return () => {
        if (boostTimer) window.clearTimeout(boostTimer);
      };
    }

    if (!rafRef.current) {
      lastNowRef.current = performance.now();
      const loop = (now: number) => {
        const dt = Math.min((now - lastNowRef.current) / 1000, 1 / 30);
        lastNowRef.current = now;
        const sub = 4;
        for (let i = 0; i < sub; i++) stepSpring(s, dt / sub);
        paintBar(s.x);
        if (Math.abs(s.x - s.t) < 0.05 && Math.abs(s.v) < 0.05) {
          s.x = s.t;
          s.v = 0;
          paintBar(s.t);
          rafRef.current = 0;
          return;
        }
        rafRef.current = requestAnimationFrame(loop);
      };
      rafRef.current = requestAnimationFrame(loop);
    }

    return () => {
      if (boostTimer) window.clearTimeout(boostTimer);
    };
  }, [targetPct, paintBar]);

  const isFinishingLast = totalCount > 0 && open === 0;
  const isUnstarted = totalCount > 0 && doneCount === 0;
  const hasProgress = targetPct > 0;

  const title = isFinishingLast ? "这一步也做到啦" : `${open} 项正在慢慢实现`;

  return (
    <section
      ref={cardRef}
      className={`d1-agreement-progress${isFinishingLast ? " is-complete" : ""}${
        glowBoost ? " is-boost" : ""
      }`}
      aria-label="约定完成进度"
    >
      <div className="d1-ap-head">
        <strong className="d1-ap-title">{title}</strong>
        {isUnstarted ? (
          <span className="d1-ap-badge is-idle" aria-live="polite">
            待开始
          </span>
        ) : (
          <span className="d1-ap-pct" aria-live="polite">
            {displayPct}%
          </span>
        )}
      </div>
      <div
        className="d1-ap-track"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={displayPct}
        aria-label={`已完成 ${doneCount} / ${totalCount} 项约定`}
      >
        <div
          ref={fillRef}
          className={`d1-ap-fill${hasProgress ? " has-progress" : ""}`}
        >
          {hasProgress && !isFinishingLast && (
            <span className="d1-ap-spark" aria-hidden="true" />
          )}
        </div>
      </div>
    </section>
  );
}

export function AgreementsPage() {
  const { id = "" } = useParams();
  const { spaces } = useSpaces();
  const isCompanion = !!spaces.find((s) => s.id === id)?.is_companion;
  const [filter, setFilter] = useState<AgreementFilter>("ongoing");
  const {
    allItems: visible,
    counts,
    busy,
    error,
    loading,
    queryError,
    hasNextPage,
    isFetching,
    isFetchingNextPage,
    fetchNextPage,
    refetch,
    toggle,
  } = useSpaceAgreements(id, filter);

  const committedOpenCount = counts.ongoing;
  const committedDoneCount = counts.done;
  const totalCount = counts.ongoing + counts.done;
  const [liveDoneCount, setLiveDoneCount] = useState<number | null>(null);

  const effectiveDoneCount = liveDoneCount ?? committedDoneCount;
  const effectiveOpenCount = Math.max(0, totalCount - effectiveDoneCount);

  useEffect(() => {
    setLiveDoneCount(null);
  }, [committedDoneCount, filter]);

  const headingLabel =
    filter === "ongoing"
      ? "正在进行"
      : filter === "done"
        ? "已完成"
        : "协商共识";

  const handleVisualDoneChange = useCallback((nextDone: number) => {
    setLiveDoneCount(nextDone);
  }, []);

  const showProgressCard = !loading && !queryError && committedOpenCount > 0;
  const filterTabs = isCompanion
    ? ([
        ["ongoing", "进行中", effectiveOpenCount],
        ["done", "已完成", effectiveDoneCount],
      ] as const)
    : ([
        ["ongoing", "进行中", effectiveOpenCount],
        ["done", "已完成", effectiveDoneCount],
        ["negotiation", "协商", counts.negotiation],
      ] as const);

  return (
    <div className="agreements-page d1-agreements-page">
      <div className="prototype-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> 回到空间
        </Link>
      </div>
      <h1 className="d1-agreements-title">
        {isCompanion ? "和 Mango 的约定" : "我们的约定"}
      </h1>

      {showProgressCard && (
        <AgreementProgressCard
          doneCount={effectiveDoneCount}
          totalCount={totalCount}
        />
      )}

      <div className="segmented d1-agreements-seg">
        {filterTabs.map(([value, label, count]) => (
          <button
            key={value}
            type="button"
            aria-pressed={value === filter}
            onClick={() => setFilter(value)}
          >
            <span>{label}</span>
            <em className="d1-seg-count">{count}</em>
          </button>
        ))}
      </div>

      {loading && <Loading label="正在读取约定" />}
      {queryError && (
        <p role="alert">
          {queryError.message}
          <button className="text-action" onClick={() => void refetch()}>
            重试
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}

      {!loading && !queryError && !visible.length && (
        <div className="empty">
          <BrandIllustration name="shared-plans" />
          <h3>
            {filter === "negotiation"
              ? "还没有协商共识"
              : filter === "done"
                ? "还没有已完成的约定"
                : totalCount === 0
                  ? "暂时还没有约定"
                  : "进行中的约定都完成啦"}
          </h3>
          <p>
            {filter === "negotiation"
              ? "在「一起决定」里双方确认的方案会归档在这里。"
              : filter === "done"
                ? "完成的小邀请和行动项会留在这里。"
                : totalCount === 0
                  ? isCompanion
                    ? "向 Mango 发出小邀请，或接受 Mango 的邀请后，都会出现在这里；心里话不会进入约定。"
                    : "发一个小邀请，或把商量好的方案变成行动项吧。"
                  : "可以切换到「已完成」回看一起做到的事。"}
          </p>
        </div>
      )}

      {!loading && !queryError && visible.length > 0 && (
        <AgreementTodoCard
          key={filter}
          heading={headingLabel}
          countLabel={
            filter === "negotiation" ? `共 ${counts.negotiation} 项` : undefined
          }
          items={visible}
          totalCount={totalCount}
          doneCount={committedDoneCount}
          exitOnComplete={filter === "ongoing"}
          exitOnReopen={filter === "done"}
          isCompanion={isCompanion}
          disabled={busy}
          onCommitToggle={toggle}
          onVisualDoneChange={
            filter === "negotiation" ? undefined : handleVisualDoneChange
          }
        />
      )}

      {hasNextPage && (
        <button
          type="button"
          className="text-action"
          disabled={isFetching}
          onClick={() => void fetchNextPage()}
        >
          {isFetchingNextPage ? "正在读取…" : "加载更多约定"}
        </button>
      )}

      <div className="space-management-links">
        <Link className="button outline" to={"/spaces/" + id + "/cards"}>
          去心意卡
        </Link>
        {!isCompanion && (
          <Link
            className="button outline"
            to={"/spaces/" + id + "/negotiations"}
          >
            去一起商量
          </Link>
        )}
      </div>
    </div>
  );
}
