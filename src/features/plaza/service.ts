import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { forOwner } from "../../lib/session-boundary";
import { requireClient } from "../../lib/api";
import {
  BOTTLE_MOODS,
  PLAZA_PAGE_SIZE,
  RELEASE_WINDOW_MS,
  todayDateKey,
  WARM_SEALS,
  type BottleMood,
  type DriftBottle,
  type DriftSeaState,
  type PlazaActivitySummary,
  type PlazaPost,
  type PlazaSort,
  type PlazaTab,
  type ThrownBottle,
  type WarmSeal,
} from "./data";

const warmSealSchema = z.enum(["拍拍肩", "抱抱你", "送片星光"]);

const commentSchema = z.object({
  id: z.string(),
  authorId: z.string(),
  authorName: z.string(),
  authorAvatar: z.number(),
  anonymous: z.boolean().optional(),
  body: z.string(),
  createdAt: z.number(),
});

const postSchema = z.object({
  id: z.string(),
  authorId: z.string(),
  authorName: z.string(),
  authorAvatar: z.number(),
  anonymous: z.boolean().optional(),
  body: z.string(),
  createdAt: z.number(),
  likes: z.number(),
  likedByMe: z.boolean(),
  commentCount: z.number(),
  cursorAt: z.string(),
  score: z.number(),
});

const bottleMoodSchema = z.enum(BOTTLE_MOODS);

const driftBottleSchema = z.object({
  id: z.string(),
  mood: bottleMoodSchema,
  body: z.string(),
  createdAt: z.number(),
  pickId: z.string().optional(),
  pickedAt: z.number().nullable().optional(),
  deadlineAt: z.number().nullable().optional(),
  replySeal: warmSealSchema.nullable().optional(),
  replyBody: z.string().nullable().optional(),
  repliedAt: z.number().nullable().optional(),
  status: z.enum(["floating", "pending", "replied", "expired"]),
  alias: z.string(),
});

const activeBottleSchema = driftBottleSchema.extend({ pickId: z.string().uuid() });

const thrownBottleSchema = z.object({
  id: z.string(),
  mood: bottleMoodSchema,
  body: z.string(),
  createdAt: z.number(),
  echoReply: z
    .object({
      seal: warmSealSchema.nullable().optional(),
      body: z.string(),
      repliedAt: z.number(),
      alias: z.string(),
      unread: z.boolean().optional(),
    })
    .nullable()
    .optional(),
});

const driftStateSchema = z.object({
  activeBottle: activeBottleSchema.nullable(),
  unreadEchoCount: z.number(),
  latestEcho: z.object({ id: z.string(), body: z.string() }).nullable(),
  lastPickDate: z.string().nullable(),
  todayKey: z.string(),
  cooldownUntil: z.number().nullable(),
});

const activitySummarySchema = z.object({
  unreadComments: z.number().default(0),
  unreadLikes: z.number().default(0),
  totalUnread: z.number().default(0),
  latestPostId: z.string().nullable().default(null),
});

function toBottle(raw: z.infer<typeof driftBottleSchema>): DriftBottle {
  return {
    id: raw.id,
    mood: raw.mood,
    body: raw.body,
    createdAt: raw.createdAt,
    pickId: raw.pickId,
    pickedAt: raw.pickedAt ?? undefined,
    deadlineAt: raw.deadlineAt ?? undefined,
    replySeal: raw.replySeal ?? undefined,
    replyBody: raw.replyBody ?? undefined,
    repliedAt: raw.repliedAt ?? undefined,
    status: raw.status,
    alias: raw.alias,
  };
}

function toThrown(raw: z.infer<typeof thrownBottleSchema>): ThrownBottle {
  return {
    id: raw.id,
    mood: raw.mood,
    body: raw.body,
    createdAt: raw.createdAt,
    echoReply: raw.echoReply
      ? {
          seal: raw.echoReply.seal ?? undefined,
          body: raw.echoReply.body,
          repliedAt: raw.echoReply.repliedAt,
          alias: raw.echoReply.alias,
          unread: raw.echoReply.unread,
        }
      : undefined,
  };
}

function friendlyPlazaError(err: unknown, fallback: string): string {
  const msg =
    typeof err === "object" && err && "message" in err
      ? String((err as { message?: unknown }).message ?? "")
      : String(err ?? "");
  if (msg.includes("COOLDOWN_ACTIVE"))
    return "冷静期内暂时不能捞瓶或扔瓶，请等待冷静期结束。";
  if (msg.includes("DAILY_PICK_LIMIT"))
    return "今天的捞瓶机会已经用完啦，明天再来海边看看吧。";
  if (msg.includes("PENDING_BOTTLE_EXISTS"))
    return "还有一只待回应的漂流瓶，先给它写一句回音吧。";
  if (msg.includes("SEA_EMPTY"))
    return "此刻海面上暂时没有其他旅人的漂流瓶，先匿名扔一只出去吧。";
  if (msg.includes("RELEASE_WINDOW_CLOSED"))
    return "已超过 5 分钟缓冲期，请给这只瓶子写一句回音吧。";
  if (msg.includes("BOTTLE_EXPIRED"))
    return "这只漂流瓶已超过 24 小时回应时限，已进入 3 天冷静期。";
  if (msg.includes("BOTTLE_NOT_PENDING"))
    return "这只漂流瓶当前不在待回应状态，页面已刷新。";
  if (msg.includes("INVALID_POST_BODY")) return "发言内容需在 1–500 字之间。";
  if (msg.includes("INVALID_COMMENT_BODY"))
    return "评论内容需在 1–240 字之间。";
  if (msg.includes("RATE_LIMITED_POST"))
    return "发言太频繁啦，稍等一分钟再继续吧。";
  if (msg.includes("RATE_LIMITED_COMMENT"))
    return "评论发得有点快，稍等片刻再继续吧。";
  if (msg.includes("DAILY_THROW_LIMIT"))
    return "今天已经向回声海扔了 5 只瓶子，明天再来吧。";
  if (msg.includes("INVALID_BOTTLE_BODY"))
    return "漂流瓶内容需在 1–500 字之间。";
  if (msg.includes("INVALID_REPLY_BODY"))
    return "写一句回应，或先选一个暖心贴印吧。";
  if (msg.includes("ACCOUNT_DELETING")) return "账号正在注销中，暂时无法操作。";
  if (msg.includes("FORBIDDEN")) return "只能删除自己发布的内容。";
  if (msg.includes("POST_NOT_FOUND")) return "这条发言已被作者删除或隐藏。";
  return fallback;
}

const EMPTY_DRIFT: DriftSeaState = {
  activeBottle: null,
  unreadEchoCount: 0,
  latestEcho: null,
  lastPickDate: null,
  todayKey: todayDateKey(),
  cooldownUntil: null,
};

export interface UsePlazaOptions {
  tab?: PlazaTab;
  sort?: PlazaSort;
  includePosts?: boolean;
  history?: "picked" | "thrown";
}

const pagedComment = commentSchema.extend({ cursorAt: z.string() });
type PostCursor = Pick<PlazaPost, "id" | "cursorAt" | "score">;
type FeedPage = { items: PlazaPost[]; next?: PostCursor };

export function useActivityPost(postId?: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["plaza-activity-post", user, postId],
    enabled: !!user && !!postId,
    gcTime: 0,
    retry: false,
    queryFn: async () => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("plaza_activity_post", {
        p_post: postId,
      }));
      if (error) throw Error(friendlyPlazaError(error, "发言详情读取失败，请重试。"));
      const target = z.object({ post: postSchema, likeIds: z.array(z.string()) }).parse(data);
      if (target.post.id !== postId) throw Error("发言已更新，请重试。");
      return target;
    },
  });
}

export function usePlazaComments(postId?: string) {
  const { user } = useApp();
  return useInfiniteQuery({
    queryKey: ["plaza-comments", user, postId],
    enabled: !!user && !!postId,
    gcTime: 0,
    initialPageParam: null as { id: string; cursorAt: string } | null,
    queryFn: async ({ pageParam }) => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("plaza_comment_page", {
        p_post: postId,
        p_before: pageParam?.cursorAt ?? null,
        p_id: pageParam?.id ?? null,
      }));
      if (error) throw Error(friendlyPlazaError(error, "评论读取失败。"));
      return pagedComment.array().parse(data);
    },
    getNextPageParam: (page) => {
      if (page.length < 20) return;
      const { id, cursorAt } = page[page.length - 1];
      return { id, cursorAt };
    },
  });
}

type HistoryCursor = { id: string; cursorAt: string };
type HistoryPage = { picked: DriftBottle[]; thrown: ThrownBottle[]; next?: HistoryCursor };
const pickedRow = driftBottleSchema.extend({ cursorAt: z.string() });
const thrownRow = thrownBottleSchema.extend({ cursorAt: z.string() });

function useDriftHistory(user: string | null, kind?: "picked" | "thrown") {
  return useInfiniteQuery({
    queryKey: ["drift-history", user, kind],
    enabled: !!user && !!kind,
    staleTime: 30_000,
    initialPageParam: null as HistoryCursor | null,
    queryFn: async ({ pageParam }): Promise<HistoryPage> => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("drift_list_history", {
        p_kind: kind,
        p_before: pageParam?.cursorAt ?? null,
        p_id: pageParam?.id ?? null,
      }));
      if (error) throw Error("漂流记录读取失败，请重试。");
      const picked = kind === "picked" ? z.array(pickedRow).parse(data) : [];
      const thrown = kind === "thrown" ? z.array(thrownRow).parse(data) : [];
      const rows = kind === "picked" ? picked : thrown;
      const last = rows[PLAZA_PAGE_SIZE - 1];
      return {
        picked: picked.slice(0, PLAZA_PAGE_SIZE).map(toBottle),
        thrown: thrown.slice(0, PLAZA_PAGE_SIZE).map(toThrown),
        next: rows.length > PLAZA_PAGE_SIZE ? { id: last.id, cursorAt: last.cursorAt } : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
}

export function usePlaza(options?: UsePlazaOptions) {
  const { user } = useApp();
  const qc = useQueryClient();
  const tab: PlazaTab = options?.tab ?? "all";
  const sort: PlazaSort = options?.sort ?? "latest";
  const includePosts = options?.includePosts ?? true;

  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const history = useDriftHistory(user, options?.history);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const postsKey = ["plaza-posts", user, tab, sort] as const;
  const dateKey = useMemo(() => todayDateKey(now), [now]);
  useEffect(() => {
    if (!user) return;
    const snapshot = qc.getQueryData<DriftSeaState>(["drift-state", user]);
    if (snapshot && snapshot.todayKey !== dateKey) {
      void qc.invalidateQueries({ queryKey: ["drift-state", user] });
    }
    const nextMidnight = Date.parse(dateKey + "T00:00:00+08:00") + 86_400_000;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, nextMidnight - Date.now()) + 10);
    const resume = () => { if (!document.hidden) setNow(Date.now()); };
    document.addEventListener("visibilitychange", resume);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [dateKey, qc, user]);

  const driftKey = ["drift-state", user] as const;

  const postsQuery = useInfiniteQuery({
    queryKey: postsKey,
    enabled: !!user && includePosts,
    staleTime: 30_000,
    initialPageParam: null as PostCursor | null,
    queryFn: async ({ pageParam }): Promise<FeedPage> => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("plaza_feed", {
        p_only_mine: tab === "mine",
        p_sort: sort,
        p_before: pageParam?.cursorAt ?? null,
        p_id: pageParam?.id ?? null,
        p_score: pageParam?.score ?? null,
      }));
      if (error) throw Error(friendlyPlazaError(error, "广场发言读取失败。"));
      const items = z.array(postSchema).parse(data);
      const last = items[items.length - 1];
      // The server cursor must survive local inserts, hides and deletions.
      return {
        items,
        next: items.length < PLAZA_PAGE_SIZE ? undefined
          : { id: last.id, cursorAt: last.cursorAt, score: last.score },
      };
    },
    getNextPageParam: (page) => page.next,
  });

  const activityQuery = useQuery({
    queryKey: ["plaza-activity", user],
    enabled: !!user && includePosts,
    staleTime: 30_000,
    queryFn: async (): Promise<PlazaActivitySummary> => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("plaza_get_activity_summary"));
      if (error) {
        throw Error("互动提醒暂时无法读取，请重试。");
      }
      return activitySummarySchema.parse(data);
    },
  });

  const driftQuery = useQuery({
    queryKey: driftKey,
    enabled: !!user,
    staleTime: 30_000,
    queryFn: async (): Promise<DriftSeaState> => {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("drift_get_state"));
      if (error) throw Error(friendlyPlazaError(error, "回声海状态读取失败。"));
      const parsed = driftStateSchema.parse(data);
      return {
        activeBottle: parsed.activeBottle ? toBottle(parsed.activeBottle) : null,
        unreadEchoCount: parsed.unreadEchoCount,
        latestEcho: parsed.latestEcho,
        lastPickDate: parsed.lastPickDate,
        todayKey: parsed.todayKey,
        cooldownUntil: parsed.cooldownUntil,
      };
    },
  });

  const posts = useMemo(() => {
    const flat = postsQuery.data?.pages.flatMap((page) => page.items) ?? [];
    const seen = new Set<string>();
    const deduped: PlazaPost[] = [];
    for (const p of flat) {
      if (seen.has(p.id)) continue;
      seen.add(p.id);
      deduped.push(p);
    }
    return deduped;
  }, [postsQuery.data]);

  const drift = driftQuery.data ?? EMPTY_DRIFT;

  const isCoolingDown =
    drift.cooldownUntil !== null && now < drift.cooldownUntil;
  const cooldownRemainingMs = isCoolingDown
    ? Math.max(0, (drift.cooldownUntil ?? 0) - now)
    : 0;
  const hasPendingReply =
    drift.activeBottle !== null && (drift.activeBottle.deadlineAt ?? 0) > now;
  const pendingRemainingMs = hasPendingReply
    ? Math.max(0, (drift.activeBottle?.deadlineAt ?? 0) - now)
    : 0;
  const releaseRemainingMs =
    hasPendingReply && drift.activeBottle?.pickedAt
      ? Math.max(0, drift.activeBottle.pickedAt + RELEASE_WINDOW_MS - now)
      : 0;
  const canReleaseActive = releaseRemainingMs > 0;
  const pickedToday = drift.lastPickDate === (drift.todayKey || todayDateKey(now));
  const canPickToday = !isCoolingDown && !hasPendingReply && !pickedToday;
  const canThrow = !isCoolingDown;

  // 当倒计时自然跨过截止线时，向后端刷新一次真实状态
  useEffect(() => {
    if (
      drift.activeBottle?.deadlineAt &&
      now > drift.activeBottle.deadlineAt
    ) {
      void qc.invalidateQueries({ queryKey: ["drift-state", user] });
    }
  }, [now, drift.activeBottle?.deadlineAt, qc, user]);

  const updateAllPostPages = useCallback(
    (updater: (list: PlazaPost[]) => PlazaPost[]) => {
      qc.setQueriesData<InfiniteData<FeedPage>>(
        { queryKey: ["plaza-posts", user] },
        (old) =>
          old
            ? {
                ...old,
                pages: old.pages.map((page) => ({ ...page, items: updater(page.items) })),
              }
            : old,
      );
    },
    [qc, user],
  );

  const createPost = useCallback(
    async (input: {
      body: string;
      anonymous?: boolean;
    }): Promise<{ ok: boolean; error?: string }> => {
      const text = input.body.trim();
      if (!text) return { ok: false, error: "先写点什么再发布吧。" };
      setBusy(true);
      try {
        const db = requireClient();
        const { data, error } = await forOwner(db, user, db.rpc("plaza_create_post", {
          p_body: text,
          p_anonymous: !!input.anonymous,
        }));
        if (error) {
          return {
            ok: false,
            error: friendlyPlazaError(error, "发布失败，请稍后重试。"),
          };
        }
        const created = postSchema.parse(data);
        // Optimistically prepend into latest tabs (both "all" and "mine"), then refresh hot in background
        for (const t of ["all", "mine"] as const) {
          qc.setQueryData<InfiniteData<FeedPage>>(
            ["plaza-posts", user, t, "latest"],
            (old) => {
              if (!old || old.pages.length === 0) return old;
              return {
                ...old,
                pages: [
                  {
                    ...old.pages[0],
                    items: [created, ...old.pages[0].items.filter((p) => p.id !== created.id)],
                  },
                  ...old.pages.slice(1),
                ],
              };
            },
          );
        }
        void qc.invalidateQueries({ queryKey: ["plaza-posts", user] });
        return { ok: true };
      } catch (err) {
        return {
          ok: false,
          error: friendlyPlazaError(err, "发布失败，请稍后重试。"),
        };
      } finally {
        setBusy(false);
      }
    },
    [qc, user],
  );

  const refillPosts = useCallback(() => {
    // Refresh a single screen, without serially reloading every page on deeper feeds.
    const queryKey = ["plaza-posts", user];
    void qc.invalidateQueries({ queryKey, refetchType: "none" });
    void qc.refetchQueries({
      queryKey, type: "active",
      predicate: ({ state }) => (state.data as InfiniteData<FeedPage> | undefined)?.pages.length === 1,
    });
  }, [qc, user]);

  const deletePost = useCallback(
    async (postId: string): Promise<{ ok: boolean; error?: string }> => {
      const prev = qc.getQueriesData<InfiniteData<FeedPage>>({
        queryKey: ["plaza-posts", user],
      });
      updateAllPostPages((list) => list.filter((p) => p.id !== postId));
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("plaza_delete_post", {
          p_post_id: postId,
        }));
        if (error) {
          for (const [k, v] of prev) qc.setQueryData(k, v);
          return {
            ok: false,
            error: friendlyPlazaError(error, "删除失败，请稍后重试。"),
          };
        }
        refillPosts();
        void qc.invalidateQueries({ queryKey: ["plaza-activity", user] });
        return { ok: true };
      } catch (err) {
        for (const [k, v] of prev) qc.setQueryData(k, v);
        return {
          ok: false,
          error: friendlyPlazaError(err, "删除失败，请稍后重试。"),
        };
      }
    },
    [qc, refillPosts, updateAllPostPages, user],
  );

  const hidePost = useCallback(
    async (postId: string): Promise<{ ok: boolean; error?: string }> => {
      const prev = qc.getQueriesData<InfiniteData<FeedPage>>({
        queryKey: ["plaza-posts", user],
      });
      updateAllPostPages((list) => list.filter((p) => p.id !== postId));
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("plaza_hide_post", {
          p_post_id: postId,
        }));
        if (error) {
          for (const [k, v] of prev) qc.setQueryData(k, v);
          return {
            ok: false,
            error: friendlyPlazaError(error, "操作失败，请稍后重试。"),
          };
        }
        refillPosts();
        return { ok: true };
      } catch (err) {
        for (const [k, v] of prev) qc.setQueryData(k, v);
        return {
          ok: false,
          error: friendlyPlazaError(err, "操作失败，请稍后重试。"),
        };
      }
    },
    [qc, refillPosts, updateAllPostPages, user],
  );

  const reportPost = useCallback(
    async (
      postId: string,
      reason = "inappropriate",
    ): Promise<{ ok: boolean; error?: string }> => {
      const prev = qc.getQueriesData<InfiniteData<FeedPage>>({
        queryKey: ["plaza-posts", user],
      });
      updateAllPostPages((list) => list.filter((p) => p.id !== postId));
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("plaza_report_post", {
          p_post_id: postId,
          p_reason: reason,
        }));
        if (error) {
          for (const [k, v] of prev) qc.setQueryData(k, v);
          return {
            ok: false,
            error: friendlyPlazaError(error, "举报提交失败，请稍后重试。"),
          };
        }
        refillPosts();
        return { ok: true };
      } catch (err) {
        for (const [k, v] of prev) qc.setQueryData(k, v);
        return {
          ok: false,
          error: friendlyPlazaError(err, "举报提交失败，请稍后重试。"),
        };
      }
    },
    [qc, refillPosts, updateAllPostPages, user],
  );

  const deleteComment = useCallback(
    async (
      postId: string,
      commentId: string,
    ): Promise<{ ok: boolean; error?: string }> => {
      const prev = qc.getQueriesData<InfiniteData<FeedPage>>({
        queryKey: ["plaza-posts", user],
      });
      updateAllPostPages((list) =>
        list.map((p) => {
          if (p.id !== postId) return p;
          return {
            ...p,
            commentCount: Math.max(0, p.commentCount - 1),
          };
        }),
      );
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("plaza_delete_comment", {
          p_comment_id: commentId,
        }));
        if (error) {
          for (const [k, v] of prev) qc.setQueryData(k, v);
          return {
            ok: false,
            error: friendlyPlazaError(error, "删除评论失败，请重试。"),
          };
        }
        void qc.invalidateQueries({ queryKey: ["plaza-activity-post", user, postId] });
        await qc.invalidateQueries({ queryKey: ["plaza-comments", user, postId] });
        return { ok: true };
      } catch (err) {
        for (const [k, v] of prev) qc.setQueryData(k, v);
        return {
          ok: false,
          error: friendlyPlazaError(err, "删除评论失败，请重试。"),
        };
      }
    },
    [qc, updateAllPostPages, user],
  );

  const markPlazaActivityRead = useCallback(async (postId: string, comments: string[], likes: string[]) => {
    const db = requireClient();
    const { error } = await forOwner(db, user, db.rpc("plaza_mark_activity_read", {
      p_post: postId,
      p_comments: comments,
      p_likes: likes,
    }));
    if (error) throw Error("标记已读失败，请重试。");
    await qc.invalidateQueries({ queryKey: ["plaza-activity", user] });
  }, [qc, user]);

  const pendingLikes = useRef(new Set<string>());
  const toggleLike = useCallback(
    async (postId: string): Promise<void> => {
      if (pendingLikes.current.has(postId)) return;
      pendingLikes.current.add(postId);
      const apply = (likedByMe: boolean, likes: number) => {
        const update = (p: PlazaPost) => p.id === postId ? { ...p, likedByMe, likes } : p;
        updateAllPostPages((list) => list.map(update));
        qc.setQueryData<{ post: PlazaPost; likeIds: string[] }>(
          ["plaza-activity-post", user, postId],
          (old) => old && { ...old, post: update(old.post) },
        );
      };
      const snapshot = qc.getQueryData<{ post: PlazaPost }>(["plaza-activity-post", user, postId])?.post
        ?? posts.find((post) => post.id === postId);
      if (snapshot) apply(!snapshot.likedByMe, Math.max(0, snapshot.likes + (snapshot.likedByMe ? -1 : 1)));
      try {
        const db = requireClient();
        const { data, error } = await forOwner(db, user, db.rpc("plaza_toggle_like", { p_post_id: postId }));
        if (error) throw error;
        const result = z.object({ likedByMe: z.boolean(), likes: z.number() }).parse(data);
        apply(result.likedByMe, result.likes);
      } catch (error) {
        if (snapshot) apply(snapshot.likedByMe, snapshot.likes);
        if (error && typeof error === "object" && "message" in error &&
            String(error.message).includes("POST_NOT_FOUND")) {
          updateAllPostPages((list) => list.filter((p) => p.id !== postId));
          void qc.invalidateQueries({ queryKey: ["plaza-activity", user] });
        }
      } finally {
        pendingLikes.current.delete(postId);
      }
    },
    [posts, qc, updateAllPostPages, user],
  );

  const addComment = useCallback(
    async (
      postId: string,
      input: { body: string; anonymous?: boolean },
    ): Promise<{ ok: boolean; error?: string }> => {
      const text = input.body.trim();
      if (!text) return { ok: false, error: "先写一句评论吧。" };
      setBusy(true);
      try {
        const db = requireClient();
        const { data, error } = await forOwner(db, user, db.rpc("plaza_add_comment", {
          p_post_id: postId,
          p_body: text,
          p_anonymous: !!input.anonymous,
        }));
        if (error) {
          return {
            ok: false,
            error: friendlyPlazaError(error, "评论发送失败，请重试。"),
          };
        }
        commentSchema.parse(data);
        updateAllPostPages((list) =>
          list.map((p) =>
            p.id === postId
              ? {
                  ...p,
                  commentCount: p.commentCount + 1,
                }
              : p,
          ),
        );
        void qc.invalidateQueries({ queryKey: ["plaza-activity-post", user, postId] });
        await qc.invalidateQueries({ queryKey: ["plaza-comments", user, postId] });
        return { ok: true };
      } catch (err) {
        return {
          ok: false,
          error: friendlyPlazaError(err, "评论发送失败，请重试。"),
        };
      } finally {
        setBusy(false);
      }
    },
    [qc, updateAllPostPages, user],
  );

  const markEchoesRead = useCallback(async (ids: string[]) => {
    if (!ids.length) return;
    const db = requireClient();
    const { error } = await forOwner(db, user, db.rpc("drift_mark_echo_read", { p_ids: ids }));
    if (error) throw Error("回音已读状态同步失败，请重试。");
    const read = new Set(ids);
    qc.setQueryData<InfiniteData<HistoryPage>>(["drift-history", user, "thrown"], (prev) =>
      prev && {
        ...prev,
        pages: prev.pages.map((page) => ({
          ...page,
          thrown: page.thrown.map((b) =>
            read.has(b.id) && b.echoReply?.unread
              ? { ...b, echoReply: { ...b.echoReply, unread: false } }
              : b,
          ),
        })),
      },
    );
    await qc.invalidateQueries({ queryKey: ["drift-state", user] });
  }, [qc, user]);

  const throwBottle = useCallback(
    async (input: {
      mood: BottleMood;
      body: string;
    }): Promise<{ ok: boolean; error?: string }> => {
      const text = input.body.trim();
      if (!text) return { ok: false, error: "先写下一点此刻的心情吧。" };
      setBusy(true);
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("drift_throw_bottle", {
          p_mood: input.mood,
          p_body: text,
        }));
        if (error) {
          await qc.invalidateQueries({ queryKey: ["drift-state", user] });
          return {
            ok: false,
            error: friendlyPlazaError(error, "扔漂流瓶失败，请稍后再试。"),
          };
        }
        await qc.invalidateQueries({ queryKey: ["drift-state", user] });
        void qc.invalidateQueries({ queryKey: ["drift-history", user, "thrown"] });
        return { ok: true };
      } catch (err) {
        return {
          ok: false,
          error: friendlyPlazaError(err, "扔漂流瓶失败，请稍后再试。"),
        };
      } finally {
        setBusy(false);
      }
    },
    [qc, user],
  );

  const pickBottle = useCallback(async (): Promise<{
    ok: boolean;
    bottle?: DriftBottle;
    code?: "SEA_EMPTY" | string;
    error?: string;
  }> => {
    setBusy(true);
    try {
      const db = requireClient();
      const { data, error } = await forOwner(db, user, db.rpc("drift_pick_bottle"));
      if (error) {
        await qc.invalidateQueries({ queryKey: ["drift-state", user] });
        const raw = error.message ?? "";
        const code = raw.includes("SEA_EMPTY") ? "SEA_EMPTY" : undefined;
        return {
          ok: false,
          code,
          error: friendlyPlazaError(error, "捞漂流瓶失败，请稍后再试。"),
        };
      }
      const picked = toBottle(activeBottleSchema.parse(data));
      await qc.invalidateQueries({ queryKey: ["drift-state", user] });
      return { ok: true, bottle: picked };
    } catch (err) {
      const raw = err instanceof Error ? err.message : "";
      const code = raw.includes("SEA_EMPTY") ? "SEA_EMPTY" : undefined;
      return {
        ok: false,
        code,
        error: friendlyPlazaError(err, "捞漂流瓶失败，请稍后再试。"),
      };
    } finally {
      setBusy(false);
    }
  }, [qc, user]);

  const releaseActiveBottle = useCallback(async (): Promise<{
    ok: boolean;
    error?: string;
  }> => {
    const { id, pickId } = drift.activeBottle ?? {};
    if (!id || !pickId) return { ok: false, error: "当前没有可放回的漂流瓶。" };
    setBusy(true);
    try {
      const db = requireClient();
      const { error } = await forOwner(db, user, db.rpc("drift_release_bottle", {
        p_bottle_id: id,
        p_pick_id: pickId,
      }));
      if (error) {
        await qc.invalidateQueries({ queryKey: ["drift-state", user] });
        return {
          ok: false,
          error: friendlyPlazaError(error, "放回失败，请稍后再试。"),
        };
      }
      await qc.invalidateQueries({ queryKey: ["drift-state", user] });
      return { ok: true };
    } catch (err) {
      return {
        ok: false,
        error: friendlyPlazaError(err, "放回失败，请稍后再试。"),
      };
    } finally {
      setBusy(false);
    }
  }, [drift.activeBottle, qc, user]);

  const reportActiveBottle = useCallback(async (): Promise<{
    ok: boolean;
    error?: string;
  }> => {
    const { id, pickId } = drift.activeBottle ?? {};
    if (!id || !pickId) return { ok: false, error: "当前没有待处理的漂流瓶。" };
    setBusy(true);
    try {
      const db = requireClient();
      const { error } = await forOwner(db, user, db.rpc("drift_report_bottle", {
        p_bottle_id: id,
        p_pick_id: pickId,
      }));
      if (error) {
        await qc.invalidateQueries({ queryKey: ["drift-state", user] });
        return {
          ok: false,
          error: friendlyPlazaError(error, "举报处理失败，请重试。"),
        };
      }
      await qc.invalidateQueries({ queryKey: ["drift-state", user] });
      return { ok: true };
    } catch (err) {
      return {
        ok: false,
        error: friendlyPlazaError(err, "举报处理失败，请重试。"),
      };
    } finally {
      setBusy(false);
    }
  }, [drift.activeBottle, qc, user]);

  const replyActiveBottle = useCallback(
    async (input: {
      body: string;
      seal?: WarmSeal;
    }): Promise<{ ok: boolean; error?: string }> => {
      const { id, pickId } = drift.activeBottle ?? {};
      if (!id || !pickId) {
        return {
          ok: false,
          error: "这只漂流瓶已超过 24 小时回应时限，已进入 3 天冷静期。",
        };
      }
      const trimmed = input.body.trim();
      const sealHint = input.seal
        ? (WARM_SEALS.find((s) => s.id === input.seal)?.hint ?? input.seal)
        : "";
      const finalBody = trimmed || sealHint;
      if (!finalBody) {
        return { ok: false, error: "写一句回应，或先选一个暖心贴印吧。" };
      }
      setBusy(true);
      try {
        const db = requireClient();
        const { error } = await forOwner(db, user, db.rpc("drift_reply_bottle", {
          p_bottle_id: id,
          p_pick_id: pickId,
          p_body: finalBody,
          p_seal: input.seal ?? null,
        }));
        if (error) {
          await qc.invalidateQueries({ queryKey: ["drift-state", user] });
          return {
            ok: false,
            error: friendlyPlazaError(error, "送出回音失败，请稍后重试。"),
          };
        }
        await qc.invalidateQueries({ queryKey: ["drift-state", user] });
        void qc.invalidateQueries({ queryKey: ["drift-history", user, "picked"] });
        return { ok: true };
      } catch (err) {
        return {
          ok: false,
          error: friendlyPlazaError(err, "送出回音失败，请稍后重试。"),
        };
      } finally {
        setBusy(false);
      }
    },
    [drift.activeBottle, qc, user],
  );

  return {
    state: {
      posts,
      activeBottle: drift.activeBottle,
      pickedHistory: history.data?.pages.flatMap((page) => page.picked) ?? [],
      thrownBottles: history.data?.pages.flatMap((page) => page.thrown) ?? [],
      pickedHasMore: options?.history === "picked" && history.hasNextPage,
      thrownHasMore: options?.history === "thrown" && history.hasNextPage,
      lastPickDate: drift.lastPickDate,
      cooldownUntil: drift.cooldownUntil,
    },
    loading: (includePosts && postsQuery.isLoading) || driftQuery.isLoading,
    postsLoading: postsQuery.isLoading,
    hasMorePosts: postsQuery.hasNextPage,
    isFetchingMorePosts: postsQuery.isFetching,
    loadMorePosts: postsQuery.fetchNextPage,
    loadingMoreDrift: history.isFetching,
    loadMoreDriftHistory: history.fetchNextPage,
    historyLoading: history.isLoading,
    driftLoading: driftQuery.isLoading,
    error: (includePosts ? postsQuery.error ?? activityQuery.error : null) ?? driftQuery.error ?? history.error,
    refresh: () => {
      if (includePosts) {
        void postsQuery.refetch();
        void activityQuery.refetch();
      }
      void driftQuery.refetch();
      if (options?.history) void history.refetch();
    },
    busy,
    now,
    isCoolingDown,
    cooldownRemainingMs,
    hasPendingReply,
    pendingRemainingMs,
    canReleaseActive,
    releaseRemainingMs,
    pickedToday,
    canPickToday,
    canThrow,
    unreadEchoCount: drift.unreadEchoCount,
    latestEcho: drift.latestEcho,
    plazaActivity: activityQuery.data ?? {
      unreadComments: 0,
      unreadLikes: 0,
      totalUnread: 0,
      latestPostId: null,
    },
    markPlazaActivityRead,
    markEchoesRead,
    createPost,
    deletePost,
    hidePost,
    reportPost,
    toggleLike,
    addComment,
    deleteComment,
    throwBottle,
    pickBottle,
    releaseActiveBottle,
    reportActiveBottle,
    replyActiveBottle,
  };
}
