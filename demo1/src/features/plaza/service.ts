import { useCallback, useEffect, useState } from "react";
import {
  buildInitialPlazaState,
  CURRENT_USER_ID,
  ONE_DAY_MS,
  RELEASE_WINDOW_MS,
  THREE_DAYS_MS,
  todayDateKey,
  type BottleMood,
  type DriftBottle,
  type PlazaStorage,
  type WarmSeal,
} from "./data";

const STORAGE_KEY = "between-demo1-plaza-v2";
const SYNC_EVENT = "between-demo1-plaza-sync";

function reconcileDeadlines(state: PlazaStorage, now = Date.now()): PlazaStorage {
  let next = state;
  if (!Array.isArray(next.hiddenPostIds)) {
    next = { ...next, hiddenPostIds: [] };
  }
  if (
    next.activeBottle &&
    next.activeBottle.deadlineAt &&
    now > next.activeBottle.deadlineAt
  ) {
    const expired: DriftBottle = {
      ...next.activeBottle,
      status: "expired",
    };
    const penaltyUntil = next.activeBottle.deadlineAt + THREE_DAYS_MS;
    next = {
      ...next,
      activeBottle: null,
      pickedHistory: [expired, ...next.pickedHistory],
      cooldownUntil:
        next.cooldownUntil && next.cooldownUntil > penaltyUntil
          ? next.cooldownUntil
          : penaltyUntil,
    };
  }
  if (next.cooldownUntil !== null && now >= next.cooldownUntil) {
    next = { ...next, cooldownUntil: null };
  }
  return next;
}

function readStorage(): PlazaStorage {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as PlazaStorage;
      if (parsed && Array.isArray(parsed.posts) && Array.isArray(parsed.seaPool)) {
        return reconcileDeadlines(parsed);
      }
    }
  } catch {
    // ignore malformed storage
  }
  const initial = buildInitialPlazaState();
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(initial));
  } catch {
    // ignore quota error
  }
  return initial;
}

function writeStorage(next: PlazaStorage) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore quota error
  }
  window.dispatchEvent(new CustomEvent(SYNC_EVENT));
}

export function usePlaza() {
  const [state, setState] = useState<PlazaStorage>(() => readStorage());
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const sync = () => {
      const latest = readStorage();
      setState(latest);
      setNow(Date.now());
    };
    window.addEventListener(SYNC_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(SYNC_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  useEffect(() => {
    const timer = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      setState((prev) => {
        const reconciled = reconcileDeadlines(prev, t);
        if (reconciled !== prev) {
          writeStorage(reconciled);
        }
        return reconciled;
      });
    }, 30000);
    return () => window.clearInterval(timer);
  }, []);

  const commit = useCallback(
    (updater: (prev: PlazaStorage, t: number) => PlazaStorage) => {
      const t = Date.now();
      setNow(t);
      setState((prev) => {
        const clean = reconcileDeadlines(prev, t);
        const next = reconcileDeadlines(updater(clean, t), t);
        writeStorage(next);
        return next;
      });
    },
    [],
  );

  const createPost = useCallback(
    (input: {
      body: string;
      authorName: string;
      authorAvatar: number;
      anonymous?: boolean;
    }) => {
      const text = input.body.trim();
      if (!text) return;
      commit((prev, t) => ({
        ...prev,
        posts: [
          {
            id: `post-${t}`,
            authorId: CURRENT_USER_ID,
            authorName: input.authorName,
            authorAvatar: input.authorAvatar,
            anonymous: !!input.anonymous,
            body: text,
            createdAt: t,
            likes: 0,
            likedByMe: false,
            comments: [],
          },
          ...prev.posts,
        ],
      }));
    },
    [commit],
  );

  const deletePost = useCallback(
    (postId: string) => {
      commit((prev) => ({
        ...prev,
        posts: prev.posts.filter((p) => p.id !== postId),
      }));
    },
    [commit],
  );

  const hidePost = useCallback(
    (postId: string) => {
      commit((prev) => ({
        ...prev,
        hiddenPostIds: prev.hiddenPostIds.includes(postId)
          ? prev.hiddenPostIds
          : [...prev.hiddenPostIds, postId],
      }));
    },
    [commit],
  );

  const toggleLike = useCallback(
    (postId: string) => {
      commit((prev) => ({
        ...prev,
        posts: prev.posts.map((p) => {
          if (p.id !== postId) return p;
          const nextLiked = !p.likedByMe;
          return {
            ...p,
            likedByMe: nextLiked,
            likes: Math.max(0, p.likes + (nextLiked ? 1 : -1)),
          };
        }),
      }));
    },
    [commit],
  );

  const addComment = useCallback(
    (
      postId: string,
      input: {
        body: string;
        authorName: string;
        authorAvatar: number;
        anonymous?: boolean;
      },
    ) => {
      const text = input.body.trim();
      if (!text) return;
      commit((prev, t) => ({
        ...prev,
        posts: prev.posts.map((p) => {
          if (p.id !== postId) return p;
          return {
            ...p,
            comments: [
              ...p.comments,
              {
                id: `c-${t}`,
                authorId: CURRENT_USER_ID,
                authorName: input.authorName,
                authorAvatar: input.authorAvatar,
                anonymous: !!input.anonymous,
                body: text,
                createdAt: t,
              },
            ],
          };
        }),
      }));
    },
    [commit],
  );

  const deleteComment = useCallback(
    (postId: string, commentId: string) => {
      commit((prev) => ({
        ...prev,
        posts: prev.posts.map((p) =>
          p.id === postId
            ? { ...p, comments: p.comments.filter((c) => c.id !== commentId) }
            : p,
        ),
      }));
    },
    [commit],
  );

  const today = todayDateKey(now);
  const isCoolingDown =
    state.cooldownUntil !== null && now < state.cooldownUntil;
  const cooldownRemainingMs = isCoolingDown
    ? Math.max(0, (state.cooldownUntil ?? 0) - now)
    : 0;
  const hasPendingReply =
    state.activeBottle !== null &&
    (state.activeBottle.deadlineAt ?? 0) > now;
  const pendingRemainingMs = hasPendingReply
    ? Math.max(0, (state.activeBottle?.deadlineAt ?? 0) - now)
    : 0;
  const releaseRemainingMs =
    hasPendingReply && state.activeBottle?.pickedAt
      ? Math.max(0, state.activeBottle.pickedAt + RELEASE_WINDOW_MS - now)
      : 0;
  const canReleaseActive = releaseRemainingMs > 0;
  const pickedToday = state.lastPickDate === today;
  const canPickToday = !isCoolingDown && !hasPendingReply && !pickedToday;
  const canThrow = !isCoolingDown;

  const unreadEchoBottles = state.thrownBottles.filter(
    (b) => b.echoReply && b.echoReply.unread,
  );

  const markEchoesRead = useCallback(() => {
    commit((prev) => ({
      ...prev,
      thrownBottles: prev.thrownBottles.map((b) =>
        b.echoReply?.unread
          ? { ...b, echoReply: { ...b.echoReply, unread: false } }
          : b,
      ),
    }));
  }, [commit]);

  const throwBottle = useCallback(
    (input: { mood: BottleMood; body: string }): { ok: boolean; error?: string } => {
      const text = input.body.trim();
      if (!text) return { ok: false, error: "先写下一点此刻的心情吧。" };
      const t = Date.now();
      const latest = reconcileDeadlines(readStorage(), t);
      if (latest.cooldownUntil !== null && t < latest.cooldownUntil) {
        return {
          ok: false,
          error: "冷静期内暂时不能扔漂流瓶，请等待冷静期结束。",
        };
      }
      commit((prev, ts) => ({
        ...prev,
        thrownBottles: [
          {
            id: `thrown-${ts}`,
            mood: input.mood,
            body: text,
            createdAt: ts,
          },
          ...prev.thrownBottles,
        ],
      }));
      return { ok: true };
    },
    [commit],
  );

  const pickBottle = useCallback((): {
    ok: boolean;
    bottle?: DriftBottle;
    error?: string;
  } => {
    const t = Date.now();
    const latest = reconcileDeadlines(readStorage(), t);
    if (latest.cooldownUntil !== null && t < latest.cooldownUntil) {
      return { ok: false, error: "冷静期内暂时不能捞漂流瓶。" };
    }
    if (latest.activeBottle) {
      return {
        ok: false,
        bottle: latest.activeBottle,
        error: "还有一只待回应的漂流瓶，先给它写一句回音吧。",
      };
    }
    if (latest.lastPickDate === todayDateKey(t)) {
      return {
        ok: false,
        error: "今天的捞瓶机会已经用完啦，明天再来海边看看吧。",
      };
    }

    const pool =
      latest.seaPool.length > 0
        ? latest.seaPool
        : buildInitialPlazaState(t).seaPool;
    const [pickedRaw, ...rest] = pool;
    const picked: DriftBottle = {
      ...pickedRaw,
      id: `picked-${t}`,
      pickedAt: t,
      deadlineAt: t + ONE_DAY_MS,
      status: "pending",
    };

    commit((prev, ts) => ({
      ...prev,
      seaPool: rest.length > 0 ? rest : buildInitialPlazaState(ts).seaPool,
      activeBottle: picked,
      lastPickDate: todayDateKey(ts),
    }));
    return { ok: true, bottle: picked };
  }, [commit]);

  /** 捞起后 5 分钟内可轻轻放回海里：当日次数不退还，但不触发 3 天冷静期 */
  const releaseActiveBottle = useCallback((): { ok: boolean; error?: string } => {
    const t = Date.now();
    const latest = reconcileDeadlines(readStorage(), t);
    if (!latest.activeBottle || !latest.activeBottle.pickedAt) {
      return { ok: false, error: "当前没有可放回的漂流瓶。" };
    }
    if (t > latest.activeBottle.pickedAt + RELEASE_WINDOW_MS) {
      return {
        ok: false,
        error: "已超过 5 分钟缓冲期，请给这只瓶子写一句回应吧。",
      };
    }
    commit((prev) => {
      if (!prev.activeBottle) return prev;
      const returned: DriftBottle = {
        ...prev.activeBottle,
        pickedAt: undefined,
        deadlineAt: undefined,
        status: "floating",
      };
      return {
        ...prev,
        activeBottle: null,
        seaPool: [...prev.seaPool, returned],
      };
    });
    return { ok: true };
  }, [commit]);

  /** 举报不当漂流瓶：立即移出且不触发 3 天惩罚 */
  const reportActiveBottle = useCallback(() => {
    commit((prev) => ({
      ...prev,
      activeBottle: null,
    }));
  }, [commit]);

  const replyActiveBottle = useCallback(
    (input: {
      body: string;
      seal?: WarmSeal;
    }): { ok: boolean; error?: string } => {
      const text = input.body.trim();
      if (!text && !input.seal) {
        return { ok: false, error: "写一句回应，或先选一个暖心贴印吧。" };
      }
      const t = Date.now();
      const latest = reconcileDeadlines(readStorage(), t);
      if (!latest.activeBottle) {
        return {
          ok: false,
          error: "这只漂流瓶已超过 24 小时回应时限，已进入 3 天冷静期。",
        };
      }
      commit((prev, ts) => {
        if (!prev.activeBottle) return prev;
        const answered: DriftBottle = {
          ...prev.activeBottle,
          replySeal: input.seal,
          replyBody: text || undefined,
          repliedAt: ts,
          status: "replied",
        };
        return {
          ...prev,
          activeBottle: null,
          pickedHistory: [answered, ...prev.pickedHistory],
        };
      });
      return { ok: true };
    },
    [commit],
  );

  /** 原型演示辅助：模拟超过 24 小时未回 -> 立刻进入 3 天冷静期 */
  const simulateExpirePenalty = useCallback(() => {
    commit((prev, ts) => {
      const baseBottle: DriftBottle = prev.activeBottle ?? {
        id: `expired-demo-${ts}`,
        mood: "有点累",
        body: "（演示用）这是一只未在 24 小时内得到回应的匿名漂流瓶。",
        createdAt: ts - ONE_DAY_MS - 3600000,
        pickedAt: ts - ONE_DAY_MS - 60000,
        deadlineAt: ts - 60000,
        status: "expired",
        alias: "潮汐来信 · 匿名旅人",
      };
      const expired: DriftBottle = {
        ...baseBottle,
        deadlineAt: ts - 1000,
        status: "expired",
      };
      return {
        ...prev,
        activeBottle: null,
        pickedHistory: [expired, ...prev.pickedHistory],
        cooldownUntil: ts + THREE_DAYS_MS,
      };
    });
  }, [commit]);

  /** 原型演示辅助：为最新一只尚未收到回音的扔出瓶子模拟一条陌生人回音 */
  const simulateIncomingEcho = useCallback(() => {
    commit((prev, ts) => {
      const targetIdx = prev.thrownBottles.findIndex((b) => !b.echoReply);
      const nextThrown = [...prev.thrownBottles];
      const echo = {
        seal: "抱抱你" as WarmSeal,
        body: "海风把你的心事吹到我这里啦，希望明天的阳光照进来时，你会觉得轻松一点点。",
        repliedAt: ts,
        alias: "路过的匿名旅人",
        unread: true,
      };
      if (targetIdx >= 0) {
        nextThrown[targetIdx] = { ...nextThrown[targetIdx], echoReply: echo };
      } else {
        nextThrown.unshift({
          id: `thrown-demo-${ts}`,
          mood: "平静",
          body: "把今晚的一点小情绪装进瓶子里，顺着潮水漂向远方。",
          createdAt: ts - 3600000,
          echoReply: echo,
        });
      }
      return { ...prev, thrownBottles: nextThrown };
    });
  }, [commit]);

  const resetDriftDemo = useCallback(() => {
    commit((prev) => ({
      ...prev,
      activeBottle: null,
      lastPickDate: null,
      cooldownUntil: null,
    }));
  }, [commit]);

  return {
    state,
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
    unreadEchoBottles,
    markEchoesRead,
    createPost,
    deletePost,
    hidePost,
    toggleLike,
    addComment,
    deleteComment,
    throwBottle,
    pickBottle,
    releaseActiveBottle,
    reportActiveBottle,
    replyActiveBottle,
    simulateExpirePenalty,
    simulateIncomingEcho,
    resetDriftDemo,
  };
}
