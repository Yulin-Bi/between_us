import { useState, useEffect, useRef, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { useSpaces } from "../spaces/service";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { isAgentServerEnabled } from "../../lib/agent-client";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import { forOwner } from "../../lib/session-boundary";
import { supabase } from "../../lib/client";
import { BrandIllustration } from "../../components/brand/assets";

import {
  currentProposalOf,
  topicSchema,
  negotiationDetailSchema,
} from "./schema";
import { useAgendaClock } from "./agenda";

const NEGOTIATION_PAGE_SIZE = 20;
type NegotiationCursor = { created_at: string; id: string } | undefined;

const states: Record<string, string> = {
  INVITED: "等待另一方参与",
  COLLECTING: "整理双方想法",
  READY: "可以生成建议",
  GENERATING: "正在整理建议",
  PROPOSAL_PENDING: "有一份建议等你决定",
  AGREED: "双方已确认",
  CANCELLED: "已取消",
  DECLINED: "这一版没有通过",
  EXPIRED: "已过期",
  FAILED: "这次整理没有完成",
};

export function stateTone(status: string) {
  if (["INVITED", "PROPOSAL_PENDING"].includes(status)) return " warm";
  if (["CANCELLED", "DECLINED", "EXPIRED", "FAILED"].includes(status))
    return " muted";
  if (["COLLECTING", "READY", "GENERATING"].includes(status)) return " blue";
  return "";
}

function useRefresh(scope: string, detail = false) {
  const { user } = useApp();
  const client = useQueryClient();
  useEffect(() => {
    if (!supabase || !detail || !user) return;
    let timer: number | undefined;
    const refresh = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        void client.invalidateQueries({
          queryKey: ["negotiation", "detail", user, scope],
        });
        void client.invalidateQueries({ queryKey: ["space-summary", user] });
      }, 120);
    };
    const channel = supabase
      .channel("negotiation-" + scope)
      .on(
        "postgres_changes",
        {
          event: "*",
          schema: "public",
          table: "negotiations",
          filter: "id=eq." + scope,
        },
        refresh,
      )
      .subscribe((status) => {
        if (status === "SUBSCRIBED") refresh();
      });
    window.addEventListener("online", refresh);
    return () => {
      window.clearTimeout(timer);
      void supabase?.removeChannel(channel);
      window.removeEventListener("online", refresh);
    };
  }, [scope, client, detail, user]);
  return async (body: Record<string, unknown>) => {
    const result = await invoke("negotiation", body, user);
    void client.invalidateQueries({ queryKey: ["space-summary", user] });
    await client.invalidateQueries({ queryKey: ["negotiation"] });
    await client.invalidateQueries({ queryKey: ["tasks"] });
    await client.invalidateQueries({ queryKey: ["agreements-page"] });
    await client.invalidateQueries({ queryKey: ["shared-memory"] });
    await client.invalidateQueries({ queryKey: ["shared-memory-overview"] });
    return result;
  };
}

export function Negotiations({ compose = false }: { compose?: boolean }) {
  const { id = "" } = useParams();
  const { user } = useApp();
  const { spaces } = useSpaces();
  const isCompanion = !!spaces.find((s) => s.id === id)?.is_companion;
  const action = useRefresh(id);
  const [topic, setTopic] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const navigateTo = useNavigate();

  const [pendingOnly, setPendingOnly] = useState(false);
  const query = useInfiniteQuery({
    queryKey: ["negotiation", "list", user, id, pendingOnly],
    enabled: !!user && !isCompanion && !compose,
    staleTime: Infinity,
    refetchOnReconnect: false,
    initialPageParam: undefined as NegotiationCursor,
    queryFn: async ({ pageParam }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("list_negotiation_topics", {
          p_relationship: id,
          p_pending: pendingOnly,
          p_before_at: pageParam?.created_at,
          p_before_id: pageParam?.id,
          p_limit: NEGOTIATION_PAGE_SIZE + 1,
        }),
      );
      if (error) throw error;
      const { items, attention, pendingCount, clock } = z
        .object({
          items: z.array(topicSchema),
          attention: topicSchema.nullable(),
          pendingCount: z.number(),
          clock: z.string().nullable(),
        })
        .parse(data);
      const topics = items.slice(0, NEGOTIATION_PAGE_SIZE);
      const last = topics.at(-1);
      const next: NegotiationCursor =
        items.length > NEGOTIATION_PAGE_SIZE && last
          ? { created_at: last.created_at, id: last.id }
          : undefined;
      return { topics, attention, pendingCount, clock, next };
    },
    getNextPageParam: (page) => page.next,
  });
  const firstPage = query.data?.pages[0];
  useAgendaClock(user, id, "topics", compose ? null : firstPage?.clock);

  const members = useQuery({
    queryKey: ["relationship-members", id],
    enabled: compose,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationship_members")
        .select("user_id")
        .eq("relationship_id", id);
      if (error) throw Error("成员状态读取失败");
      return data.length;
    },
  });
  const needsPeer = members.data !== undefined && members.data < 2;
  const allPages = query.data?.pages ?? [];
  const allTopics = allPages.flatMap((p) => p.topics);
  const attention = firstPage?.attention;
  const attentionSub =
    attention?.status === "PROPOSAL_PENDING"
      ? "有一份共同建议等你查看与确认"
      : attention?.status === "INVITED"
        ? "对方想和你商量这件事，参与与否由你决定"
        : attention?.status === "READY"
          ? "双方想法已就绪，查看共同建议的生成进度"
          : "写下你对这件事的想法，双方提交后整理建议";

  if (isCompanion) return <Navigate to={`/spaces/${id}/tasks`} replace />;

  return (
    <div className="negotiation-page">
      <div className="prototype-top">
        <Link
          className="back"
          to={"/spaces/" + id + (compose ? "/negotiations" : "")}
        >
          <Icon name="back" size={17} /> {compose ? "全部商量" : "回到空间"}
        </Link>
      </div>
      <div className="d1-title-action-row">
        <h1>{compose ? "你想商量什么？" : "一起决定"}</h1>
        {!compose && (
          <Link
            className="d1-icon-circle"
            to={`/spaces/${id}/negotiations/new`}
            aria-label="发起商量"
            title="发起商量"
          >
            <svg
              width="19"
              height="19"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.05"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 5.25v13.5M5.25 12h13.5" />
            </svg>
          </Link>
        )}
      </div>

      {compose && (
        <>
          <form
            className="d1-journal-composer d1-topic-composer"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!topic.trim() || needsPeer) return;
              setBusy(true);
              try {
                await action({
                  action: "start",
                  relationshipId: id,
                  topic: topic.trim(),
                  requestId: crypto.randomUUID(),
                });
                setTopic("");
                setError("");
                navigateTo(`/spaces/${id}/negotiations`);
              } catch (e) {
                setError(e instanceof Error ? e.message : "发起失败");
              } finally {
                setBusy(false);
              }
            }}
          >
            <label className="d1-journal-field">
              <span className="sr-only">商量的主题</span>
              <textarea
                aria-label="商量的主题"
                required
                rows={3}
                maxLength={120}
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="写一件想一起商量的事，例如：周末去哪里散步？"
              />
            </label>
            <div className="d1-journal-bar">
              <div className="d1-journal-bar-left">
                <small className="d1-journal-count">{topic.length} / 120</small>
              </div>
              <div className="d1-journal-bar-right">
                <Button
                  className="d1-journal-save"
                  disabled={busy || !topic.trim() || needsPeer}
                >
                  {busy ? "发起中…" : "发起"}
                </Button>
              </div>
            </div>
          </form>

          {needsPeer && (
            <p className="privacy-footnote">
              <Icon name="lock" size={16} />
              这个空间目前只有你自己。先邀请对方加入，两个人都在之后才能发起一起决定。
            </p>
          )}

          <div className="d1-mini-flow" aria-label="商量流程">
            <div className="d1-mini-flow-steps">
              <span>
                <i>1</i>邀请对方
              </span>
              <em aria-hidden="true">→</em>
              <span>
                <i>2</i>各自整理
              </span>
              <em aria-hidden="true">→</em>
              <span>
                <i>3</i>共同决定
              </span>
            </div>
          </div>
        </>
      )}

      {(error || query.error) && (
        <p role="alert">{error || "加载失败，请刷新重试"}</p>
      )}
      {query.isLoading && !compose && <Loading label="正在加载议题" />}

      {!compose && !query.isLoading && !query.error && (
        <>
          <div className="section-heading">
            <h2>现在需要你做的事</h2>
            <small>
              {attention
                ? `${firstPage?.pendingCount} 项待查看`
                : "目前没有待办"}
            </small>
          </div>
          {attention ? (
            <div className="d1-group">
              <Link
                className="prototype-feature"
                to={"/negotiations/" + attention.id}
              >
                <span className="feature-figure">
                  <Icon name="discuss" />
                </span>
                <span>
                  <strong>{attention.topic}</strong>
                  <small>{attentionSub}</small>
                </span>
                <Icon name="next" size={18} />
              </Link>
            </div>
          ) : (
            <div className="d1-surface-card">
              <p className="card-caption" style={{ margin: 0 }}>
                没有需要你立即确认的议题。
              </p>
            </div>
          )}

          <div className="section-heading">
            <h2>{pendingOnly ? "待处理的商量" : "全部商量"}</h2>
            {(!!attention || pendingOnly) && (
              <button
                className="text-action"
                type="button"
                onClick={() => setPendingOnly(!pendingOnly)}
              >
                {pendingOnly ? "查看全部商量" : "只看待处理"}
              </button>
            )}
            <small>{allTopics.length} 个议题</small>
          </div>
          {!allTopics.length ? (
            <div className="empty">
              <BrandIllustration name="negotiation" />
              <h3>{pendingOnly ? "当前没有待处理的商量" : "还没有议题"}</h3>
              {!pendingOnly && <p>先写下想商量的事，再邀请对方自愿参与。</p>}
            </div>
          ) : (
            <>
              <div className="d1-group">
                {allTopics.map((n) => (
                  <Link
                    className="prototype-feature"
                    to={"/negotiations/" + n.id}
                    key={n.id}
                  >
                    <span className="feature-figure">
                      <Icon name="discuss" />
                    </span>
                    <span>
                      <strong>{n.topic}</strong>
                      <small>{states[n.status] ?? n.status}</small>
                    </span>
                    <Icon name="next" size={18} />
                  </Link>
                ))}
              </div>
              {query.hasNextPage && (
                <div className="d1-list-load-more">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={query.isFetchingNextPage}
                    onClick={() => void query.fetchNextPage()}
                  >
                    {query.isFetchingNextPage ? "正在加载…" : "加载更多商量"}
                  </Button>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

type ReaderRecord = {
  eyebrow: string;
  title: string;
  content: string;
  footnote?: string;
};

const STEP_LABELS = ["邀请", "想法", "建议", "决定"] as const;

function stepForStatus(status: string): number {
  if (status === "INVITED") return 0;
  if (status === "COLLECTING") return 1;
  if (status === "READY" || status === "GENERATING") return 2;
  return 3;
}

export function Negotiation() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const client = useQueryClient();
  const visibilityEpoch = useRef(0);
  const action = useRefresh(id, true);
  const [brief, setBrief] = useState("");
  const [draftShare, setDraftShare] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [readerKey, setReader] = useState<"mine" | "peer" | "proposal" | null>(
    null,
  );
  const [activeStep, setActiveStep] = useState(0);
  const [dragX, setDragX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const lastStatusRef = useRef<string | null>(null);
  const dragRef = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);
  const confirm = useConfirm();

  const query = useQuery({
    queryKey: ["negotiation", "detail", user, id],
    staleTime: 0,
    gcTime: 0,
    refetchInterval: (q) =>
      q.state.data?.peerBrief.shared
        ? 10_000
        : q.state.data &&
            [
              "INVITED",
              "COLLECTING",
              "READY",
              "GENERATING",
              "PROPOSAL_PENDING",
            ].includes(q.state.data.n.status)
          ? 30_000
          : false,
    queryFn: async () => {
      const epoch = visibilityEpoch.current;
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("get_negotiation_detail", {
          p_negotiation_id: id,
        }),
      );
      if (error || !data) throw Error("读取失败");
      const raw = negotiationDetailSchema.parse(data);
      // A result from before a background/offline transition cannot re-open
      // a previously shared text, even if it completes after reconnecting.
      const shareable =
        raw.n.shareable && Date.parse(raw.n.expires_at) > Date.now();
      const showPeer =
        shareable && raw.peerBrief.shared && !document.hidden &&
        navigator.onLine && epoch === visibilityEpoch.current;
      return {
        n: { ...raw.n, shareable },
        c: raw.c,
        peerBrief: showPeer
          ? raw.peerBrief
          : { ...raw.peerBrief, shared: false, brief: null },
        p: currentProposalOf(raw),
        allProposals: raw.proposals,
        contributionVersions: raw.contributionVersions,
        votes: raw.votes,
      };
    },
  });

  const savedBrief = query.data?.c?.private_draft ?? "";
  const version = query.data?.n.current_version;
  useEffect(() => {
    setBrief(savedBrief);
    setDraftShare(false);
  }, [id, version, savedBrief, query.data?.c?.brief_revision]);
  useEffect(() => {
    setReader(null);
  }, [
    id,
    version,
    user,
    query.data?.peerBrief.shared,
    query.data?.peerBrief.brief,
    query.error,
  ]);
  type NegotiationData = typeof query.data;
  const expiresAt = query.data?.n.expires_at;
  useEffect(() => {
    const queryKey = ["negotiation", "detail", user, id];
    const close = () => {
      visibilityEpoch.current++;
      setReader(null);
      // The card excerpt and the expanded reader share one cached source.
      // Erase it on loss of visibility instead of just dismissing the reader.
      client.setQueryData<NegotiationData>(queryKey, (data) => {
        if (!data) return data;
        const expired = Date.parse(data.n.expires_at) <= Date.now();
        return {
          ...data,
          n: expired ? { ...data.n, shareable: false } : data.n,
          peerBrief: { ...data.peerBrief, shared: false, brief: null },
        };
      });
    };
    const visibility = () => {
      if (document.hidden) close();
      else if (navigator.onLine) void client.invalidateQueries({ queryKey });
    };
    const delay = expiresAt ? Date.parse(expiresAt) - Date.now() : 0;
    const timer = delay > 0 && delay <= 2_147_483_647
      ? window.setTimeout(close, delay)
      : undefined;
    window.addEventListener("offline", close);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("offline", close);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [client, id, user, expiresAt]);

  const negotiationStatus = query.data?.n.status;
  useEffect(() => {
    if (negotiationStatus && negotiationStatus !== lastStatusRef.current) {
      lastStatusRef.current = negotiationStatus;
      setActiveStep(stepForStatus(negotiationStatus));
    }
  }, [negotiationStatus]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (readerKey) {
        if (e.key === "Escape") setReader(null);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "TEXTAREA" || tag === "INPUT") return;
      if (e.key === "ArrowLeft") setActiveStep((s) => Math.max(0, s - 1));
      else if (e.key === "ArrowRight")
        setActiveStep((s) => Math.min(STEP_LABELS.length - 1, s + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [readerKey]);

  // A remount, a second tab or a new version may race the first claimant.
  // Only auto-start an unpaid version once. Paid attempts require an explicit retry.
  const generationKey = id + ":" + (version ?? 0);
  const attempted = useRef<string | null>(null);
  const [generationError, setGenerationError] = useState<string | null>(null);
  const [generating, setGenerating] = useState<string | null>(null);
  const retryRequired = query.data?.n.retry_required === true;
  const requestGeneration = async (manual = false) => {
    if (!version || generating === generationKey) return;
    attempted.current = generationKey;
    setGenerationError(null);
    setGenerating(generationKey);
    // If the network never settles, the DB lease still expires after two minutes.
    let timer: number | undefined;
    try {
      await Promise.race([
        action({
          action: "generate",
          expectedAttempts: manual ? query.data?.n.attempt_count : 0,
          negotiationId: id,
          version,
          requestId: crypto.randomUUID(),
        }),
        new Promise<never>((_, reject) => {
          timer = window.setTimeout(() => reject(Error("生成超时")), 125_000);
        }),
      ]);
    } catch {
      // A lost response can mean the peer won or that the result was already saved.
      setGenerationError(generationKey);
      void query.refetch();
    } finally {
      window.clearTimeout(timer);
      setGenerating((active) => (active === generationKey ? null : active));
    }
  };
  useEffect(() => {
    if (
      negotiationStatus === "READY" &&
      !query.isFetching &&
      !query.error &&
      !retryRequired &&
      attempted.current !== generationKey
    ) {
      void requestGeneration();
    }
    // The version and persisted claim state are the only auto-start triggers.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    negotiationStatus,
    generationKey,
    retryRequired,
    query.isFetching,
    query.error,
  ]);

  if (query.isLoading) return <Loading label="正在读取议题" />;
  if (query.error || !query.data)
    return (
      <p role="alert">
        议题不存在、已退出空间或网络不可用。
        <button className="text-action" onClick={() => void query.refetch()}>
          重试
        </button>
      </p>
    );

  const { n, c, peerBrief, p, allProposals, contributionVersions, votes } =
    query.data;
  const approved =
    !!c?.approved_at &&
    !c.revoked_at &&
    c.consent_version === n.current_version;
  const shareBrief = n.shareable && (approved ? !!c?.share_with_peer : draftShare);
  const peerName = peerBrief.peerName || "对方";
  const toggleShareBrief = async (next: boolean) => {
    if (!approved || !c || sharing) return;
    setSharing(true);
    setError("");
    try {
      const db = requireClient();
      const res = await forOwner(
        db,
        user,
        db.rpc("set_negotiation_share_brief", {
          p_negotiation_id: id,
          p_version: n.current_version,
          p_revision: c.brief_revision,
          p_share: next,
        }),
      );
      if (res.error) throw res.error;
    } catch {
      setError("未确认原文共享状态，正在重新读取");
    } finally {
      await query.refetch();
      setSharing(false);
    }
  };
  const currentVotes = p ? votes.filter((v) => v.proposal_id === p.id) : [];
  const acceptedCount = currentVotes.filter(
    (v) => v.decision === "accept",
  ).length;
  const mineAccepted = currentVotes.some(
    (v) => v.user_id === user && v.decision === "accept",
  );
  const peerAccepted = currentVotes.some(
    (v) => v.user_id !== user && v.decision === "accept",
  );
  const terminal = [
    "AGREED",
    "CANCELLED",
    "DECLINED",
    "EXPIRED",
    "FAILED",
  ].includes(n.status);
  const currentStageIndex = stepForStatus(n.status);

  const run = async (name: string, extra: Record<string, unknown> = {}) => {
    setBusy(true);
    setError("");
    try {
      await action({
        action: name,
        negotiationId: id,
        version: n.current_version,
        ...(name === "approve" || name === "draft"
          ? { briefRevision: c?.brief_revision }
          : {}),
        ...extra,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
      if (name === "approve" || name === "draft") void query.refetch();
    } finally {
      setBusy(false);
    }
  };

  const previousProposal = allProposals.find(
    (x) => x.version === n.current_version - 1,
  );
  const iRequestedRevision =
    !!previousProposal &&
    votes.some(
      (v) =>
        v.proposal_id === previousProposal.id &&
        v.user_id === user &&
        v.decision === "revise",
    );

  const rubberband = (offset: number, dim: number, factor = 0.26) =>
    (offset * dim * factor) / (dim + factor * Math.abs(offset));

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, a, textarea, input")) return;
    dragRef.current = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      captured: false,
      lastX: e.clientX,
      lastT: performance.now(),
      vx: 0,
    };
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragRef.current;
    if (!s || s.id !== e.pointerId) return;
    const dx = e.clientX - s.x;
    const dy = e.clientY - s.y;
    if (!s.captured) {
      if (Math.abs(dx) <= 6 || Math.abs(dx) <= Math.abs(dy)) return;
      s.captured = true;
      setDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    const now = performance.now();
    const dt = Math.max(1, now - s.lastT);
    s.vx = s.vx * 0.45 + ((e.clientX - s.lastX) / dt) * 0.55;
    s.lastX = e.clientX;
    s.lastT = now;

    const width = viewportRef.current?.clientWidth || 350;
    const atStart = activeStep === 0 && dx > 0;
    const atEnd = activeStep === STEP_LABELS.length - 1 && dx < 0;
    setDragX(atStart || atEnd ? rubberband(dx, width) : dx);
  };

  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragRef.current;
    if (!s || s.id !== e.pointerId) return;
    const wasCaptured = s.captured;
    const vx = s.vx;
    const dx = e.clientX - s.x;
    dragRef.current = null;
    setDragging(false);
    setDragX(0);
    if (!wasCaptured) return;
    const width = viewportRef.current?.clientWidth || 350;
    const projected = dx + vx * 160;
    if (projected < -width * 0.22 && activeStep < STEP_LABELS.length - 1) {
      setActiveStep((prev) => prev + 1);
    } else if (projected > width * 0.22 && activeStep > 0) {
      setActiveStep((prev) => prev - 1);
    }
  };

  const latestSubmittedBrief = approved
    ? c.private_draft
    : (contributionVersions.at(-1)?.brief ?? "");
  const openPeer = async () => {
    const epoch = visibilityEpoch.current;
    const fresh = await query.refetch();
    if (
      epoch === visibilityEpoch.current &&
      navigator.onLine &&
      !fresh.error &&
      fresh.data?.peerBrief.shared &&
      fresh.data.n.current_version === version &&
      fresh.data.peerBrief.brief === peerBrief.brief &&
      document.visibilityState === "visible"
    ) {
      setReader("peer");
    }
  };

  const reader: ReaderRecord | null =
    readerKey === "peer" && peerBrief.shared && peerBrief.brief
      ? {
          eyebrow: "第 2 步 · 整理想法",
          title: `${peerName}的想法原文`,
          content: peerBrief.brief!,
          footnote: `${peerName}已允许你在本次商量中查看原文`,
        }
      : readerKey === "mine" && latestSubmittedBrief
        ? {
            eyebrow: `第 2 步 · 我的想法（第 ${n.current_version} 版）`,
            title: "我的想法原文",
            content: latestSubmittedBrief,
            footnote: shareBrief
              ? `已开启公开，${peerName}可查看这段原文`
              : "当前仅自己可见；Mango 在隔离环境内综合双方诉求。",
          }
        : readerKey === "proposal" && p
          ? {
              eyebrow: `第 3 步 · 共同建议（第 ${p.version} 版）`,
              title: p.title,
              content: [
                p.description,
                p.tasks_json.length > 0
                  ? "\n行动步骤：\n" +
                    p.tasks_json
                      .map((t, i) => `${i + 1}. ${t.title}`)
                      .join("\n")
                  : "",
                p.rationale_public ? `\n考量说明：${p.rationale_public}` : "",
              ]
                .filter(Boolean)
                .join("\n"),
              footnote: isAgentServerEnabled()
                ? "由客观第三方中立调解并经隐私边界校验，未引用双方私密原文。"
                : undefined,
            }
          : null;
  const slides = [
    {
      key: "invite",
      title: "发起与邀请",
      badge: n.status === "INVITED" ? "等待回应" : "双方已加入",
      body: (
        <>
          <p className="d1-step-lead">
            {n.status === "INVITED"
              ? n.created_by !== user
                ? "对方想和你商量这件事，参与与否由你自己决定。"
                : "对方会看到议题名称，并自行决定是否参与，不需要催促。"
              : "双方均已自愿加入本次商量，现已进入后续步骤。"}
          </p>
          <div className="d1-step-meta-list">
            <div className="d1-step-meta-item">
              <span>发起方</span>
              <strong>{n.created_by === user ? "我" : "对方"}</strong>
            </div>
            <div className="d1-step-meta-item">
              <span>当前版本</span>
              <strong>第 {n.current_version} 版</strong>
            </div>
            <div className="d1-step-meta-item">
              <span>参与状态</span>
              <strong>
                {n.status === "INVITED" ? "等待对方加入" : "双方已加入"}
              </strong>
            </div>
            <div className="d1-step-meta-item">
              <span>想法原文</span>
              <strong>
                {shareBrief ? `允许${peerName}查看` : "仅自己可见"}
              </strong>
            </div>
          </div>
          {n.status === "INVITED" && (
            <div className="d1-step-actions" style={{ marginTop: 14 }}>
              {n.created_by !== user ? (
                <div className="d1-step-btn-row">
                  <Button
                    className="d1-step-primary-btn"
                    disabled={busy}
                    onClick={() => void run("join")}
                  >
                    愿意参与
                  </Button>
                  <Button
                    variant="outline"
                    className="d1-step-outline-btn"
                    disabled={busy}
                    onClick={async () => {
                      if (
                        await confirm(
                          "取消后本轮不再推进，历史内容不代表新的授权。",
                          "取消这个议题？",
                        )
                      )
                        void run("cancel");
                    }}
                  >
                    暂不参与
                  </Button>
                </div>
              ) : (
                <Button
                  disabled={busy}
                  variant="ghost"
                  className="danger-ghost"
                  onClick={async () => {
                    if (
                      await confirm(
                        "取消后本轮不再推进，历史内容不代表新的授权。",
                        "取消这个议题？",
                        "danger",
                      )
                    )
                      void run("cancel");
                  }}
                >
                  取消议题
                </Button>
              )}
            </div>
          )}
        </>
      ),
    },
    {
      key: "brief",
      title:
        n.status === "COLLECTING"
          ? iRequestedRevision
            ? "说说你想怎样调整"
            : "各自整理想法"
          : "双方的想法记录",
      badge: approved
        ? "点击看完整原文"
        : n.status === "COLLECTING"
          ? "待提交"
          : shareBrief
            ? `已对${peerName}开放`
            : "仅自己可见",
      body:
        n.status === "COLLECTING" && previousProposal && !iRequestedRevision ? (
          <div className="d1-brief-private-note">
            <span>
              {peerName}想调整一些想法，等对方重新提交后会自动生成新的共同建议。
            </span>
          </div>
        ) : n.status === "COLLECTING" && !approved ? (
          <div className="form" style={{ gap: 10 }}>
            <textarea
              aria-label="我的想法"
              rows={5}
              maxLength={2000}
              value={brief}
              disabled={busy}
              onChange={(e) => setBrief(e.target.value)}
              placeholder="写下你最在意的部分或期望的安排……"
              style={{ width: "100%" }}
            />
            <div className="d1-brief-share-bar">
              <span>提交后允许{peerName}查看原文</span>
              <button
                type="button"
                role="switch"
                aria-checked={shareBrief}
                aria-label={`允许${peerName}查看原文`}
                className={`d1-ios-switch is-sm${shareBrief ? " is-on" : ""}`}
                disabled={busy || sharing}
                onClick={() => setDraftShare(!shareBrief)}
              >
                <span className="d1-ios-switch-thumb" aria-hidden="true" />
              </button>
            </div>
            <div className="d1-step-btn-row">
              <Button
                type="button"
                variant="outline"
                className="d1-step-outline-btn"
                disabled={busy || sharing || !brief.trim()}
                onClick={() => void run("draft", { brief })}
              >
                保存草稿
              </Button>
              <Button
                type="button"
                className="d1-step-primary-btn"
                disabled={busy || sharing || !brief.trim()}
                onClick={() =>
                  void run("approve", {
                    brief,
                    consent: true,
                    shareWithPeer: draftShare,
                  })
                }
              >
                提交想法
              </Button>
            </div>
          </div>
        ) : latestSubmittedBrief ? (
          <div key={c?.brief_revision} className="d1-brief-stack">
            <div className="d1-brief-block">
              <button
                type="button"
                className="d1-brief-card"
                onClick={() => setReader("mine")}
              >
                <div className="d1-brief-card-head">
                  <span className="d1-brief-who">我的想法</span>
                  <span className="d1-brief-more">
                    全文 <Icon name="next" size={13} />
                  </span>
                </div>
                <p className="d1-brief-excerpt">{latestSubmittedBrief}</p>
              </button>
              <div className="d1-brief-share-bar">
                <span>允许{peerName}查看原文</span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={shareBrief}
                  aria-label={`允许${peerName}查看原文`}
                  className={`d1-ios-switch is-sm${shareBrief ? " is-on" : ""}`}
                  disabled={!approved || busy || sharing || !n.shareable}
                  onClick={() => void toggleShareBrief(!shareBrief)}
                >
                  <span className="d1-ios-switch-thumb" aria-hidden="true" />
                </button>
              </div>
            </div>

            {peerBrief.shared && peerBrief.brief ? (
              <button
                type="button"
                className="d1-brief-card is-peer"
                onClick={() => void openPeer()}
              >
                <div className="d1-brief-card-head">
                  <span className="d1-brief-who">{peerName}的想法</span>
                  <span className="d1-brief-more">
                    全文 <Icon name="next" size={13} />
                  </span>
                </div>
                <p className="d1-brief-excerpt">{peerBrief.brief}</p>
              </button>
            ) : (
              <div className="d1-brief-private-note">
                <span>
                  {!peerBrief.hasSubmitted && n.status === "COLLECTING"
                    ? `你已提交想法，等待${peerName}完成整理。`
                    : `${peerName}已完成整理 · 原文设为仅自己可见`}
                </span>
              </div>
            )}
          </div>
        ) : (
          <div className="d1-brief-private-note">
            <span>等待双方加入后各自写下想法。</span>
          </div>
        ),
    },
    {
      key: "proposal",
      title: p?.title ?? "共同建议",
      badge: p ? `共同建议 · 第 ${p.version} 版` : "待生成",
      body:
        n.status === "READY" &&
        generating !== generationKey &&
        (retryRequired || generationError === generationKey) ? (
          <div className="negotiation-generating">
            <p role="status">上次没有生成共同建议，双方提交的想法已保留。</p>
            <Button onClick={() => void requestGeneration(true)}>
              重新生成共同建议
            </Button>
          </div>
        ) : n.status === "READY" || n.status === "GENERATING" ? (
          <div className="negotiation-generating">
            <Loading
              label={
                n.status === "READY"
                  ? "双方已就绪，正在生成共同建议"
                  : "正在整理共同建议"
              }
            />
            <p className="tiny-label">你可以离开页面，稍后回来查看。</p>
          </div>
        ) : p ? (
          <>
            <button
              type="button"
              className="d1-step-proposal-trigger"
              onClick={() => setReader("proposal")}
            >
              <p className="d1-step-proposal-body is-clamped">
                {p.description ||
                  "双方找个彼此方便的时间，先确认需求，再一起决定。"}
              </p>
              <span className="d1-step-read-more">
                查看完整建议 <Icon name="next" size={13} />
              </span>
            </button>
            {isAgentServerEnabled() && p.tasks_json.length > 0 && (
              <ol
                style={{
                  margin: "10px 0 4px",
                  paddingLeft: 18,
                  fontSize: 13.5,
                  lineHeight: 1.55,
                  color: "var(--secondary)",
                }}
              >
                {p.tasks_json.slice(0, 3).map((step, idx) => (
                  <li key={`${idx}-${step.title}`}>{step.title}</li>
                ))}
              </ol>
            )}
          </>
        ) : (
          <div className="d1-brief-private-note">
            <span>双方提交想法后，Mango 会整理一份中立的共同建议。</span>
          </div>
        ),
    },
    {
      key: "decide",
      title:
        n.status === "AGREED"
          ? "已达成共同约定"
          : ["CANCELLED", "DECLINED", "EXPIRED", "FAILED"].includes(n.status)
            ? "这次商量已结束"
            : "双方确认这一版",
      badge:
        n.status === "AGREED"
          ? "2 / 2 已确认"
          : p
            ? `${acceptedCount} / 2 已同意`
            : "待生成建议",
      body: ["CANCELLED", "DECLINED", "EXPIRED", "FAILED"].includes(
        n.status,
      ) ? (
        <div className="d1-brief-private-note">
          <span>
            {n.status === "DECLINED"
              ? "这一版建议没有通过。不想继续也没关系，之后可以新发起一个议题。"
              : "这次商量暂时结束了，之后随时可以重新发起。"}
          </span>
        </div>
      ) : !p ? (
        <div className="d1-brief-private-note">
          <span>生成共同建议后，双方各自独立确认才会成为共同约定。</span>
        </div>
      ) : (
        <>
          <div className="d1-step-summary-box">
            <small>共同建议 · 第 {p.version} 版</small>
            <strong>{p.title}</strong>
          </div>
          <div className="d1-step-votes">
            <span
              className={mineAccepted || n.status === "AGREED" ? "is-done" : ""}
            >
              <i>{mineAccepted || n.status === "AGREED" ? "✓" : "·"}</i>
              我：{mineAccepted || n.status === "AGREED" ? "已同意" : "待决定"}
            </span>
            <span
              className={peerAccepted || n.status === "AGREED" ? "is-done" : ""}
            >
              <i>{peerAccepted || n.status === "AGREED" ? "✓" : "·"}</i>
              对方：
              {peerAccepted || n.status === "AGREED" ? "已同意" : "等待中"}
            </span>
          </div>
          <div className="d1-step-actions">
            {n.status === "AGREED" ? (
              <Link
                className="d1-step-link-btn"
                to={"/spaces/" + n.relationship_id + "/tasks"}
              >
                <span>查看我们的约定</span>
                <Icon name="next" size={16} />
              </Link>
            ) : mineAccepted ? (
              <div className="d1-step-waiting">
                <p>你已同意这一版，等待对方独立确认。</p>
              </div>
            ) : n.status === "PROPOSAL_PENDING" ? (
              <div className="d1-step-btn-row">
                <Button
                  className="d1-step-primary-btn"
                  disabled={busy}
                  onClick={() =>
                    void run("vote", {
                      proposalId: p.id,
                      decision: "accept",
                      requestId: crypto.randomUUID(),
                    })
                  }
                >
                  愿意
                </Button>
                <Button
                  variant="outline"
                  className="d1-step-outline-btn"
                  disabled={busy}
                  onClick={() =>
                    void run("vote", {
                      proposalId: p.id,
                      decision: "revise",
                      requestId: crypto.randomUUID(),
                    })
                  }
                >
                  想调整
                </Button>
              </div>
            ) : null}
          </div>
        </>
      ),
    },
  ];

  return (
    <div className="negotiation-page d1-neg-detail">
      <div className="prototype-top">
        <Link
          className="back"
          to={"/spaces/" + n.relationship_id + "/negotiations"}
        >
          <Icon name="back" size={17} /> 全部商量
        </Link>
        <span
          className={`d1-neg-status-pill${n.status === "AGREED" ? " is-agreed" : ""}`}
        >
          {states[n.status] ?? n.status}
        </span>
      </div>

      <h1 className="d1-neg-title">{n.topic}</h1>
      {error && <p role="alert">{error}</p>}

      <nav className="d1-step-pills" aria-label="协商步骤">
        {STEP_LABELS.map((label, idx) => {
          const isDone = idx < currentStageIndex || n.status === "AGREED";
          const isActive = activeStep === idx;
          return (
            <button
              key={label}
              type="button"
              className={`d1-step-pill${isActive ? " is-active" : ""}${isDone ? " is-done" : ""}`}
              aria-current={isActive ? "step" : undefined}
              onClick={() => setActiveStep(idx)}
            >
              <span className="d1-step-pill-dot" aria-hidden="true">
                {isDone ? "✓" : idx + 1}
              </span>
              <span>{label}</span>
            </button>
          );
        })}
      </nav>

      <div
        ref={viewportRef}
        className={`d1-step-deck${dragging ? " is-dragging" : ""}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
      >
        <div
          className="d1-step-track"
          style={{
            transform: `translate3d(calc(${-activeStep * 100}% + ${dragX}px), 0, 0)`,
            transition: dragging
              ? "none"
              : "transform 360ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        >
          {slides.map((slide, idx) => (
            <section
              key={slide.key}
              className={`d1-step-slide${activeStep === idx ? " is-active" : ""}`}
              aria-label={`第 ${idx + 1} 步：${slide.title}`}
            >
              <article className="d1-step-card">
                <header className="d1-step-card-head">
                  <span className="d1-step-no">第 {idx + 1} 步</span>
                  <span className="d1-step-badge">{slide.badge}</span>
                </header>
                <h2 className="d1-step-card-title">{slide.title}</h2>
                <div className="d1-step-card-body">{slide.body}</div>
              </article>
            </section>
          ))}
        </div>
      </div>

      <div className="d1-step-footer" aria-hidden="true">
        <div className="d1-step-dots">
          {STEP_LABELS.map((label, idx) => (
            <button
              key={label}
              type="button"
              className={activeStep === idx ? "is-active" : undefined}
              aria-label={`切换到第 ${idx + 1} 步：${label}`}
              onClick={() => setActiveStep(idx)}
            />
          ))}
        </div>
        <span className="d1-step-hint">左右滑动可回看每一步记录</span>
      </div>

      {!terminal && n.status !== "INVITED" && (
        <div
          className="row"
          style={{ marginTop: 14, justifyContent: "center" }}
        >
          <Button
            disabled={busy}
            variant="ghost"
            className="danger-ghost"
            onClick={async () => {
              if (
                await confirm(
                  "取消后本轮不再推进，历史内容不代表新的授权。",
                  "取消这个议题？",
                  "danger",
                )
              )
                void run("cancel");
            }}
          >
            取消议题
          </Button>
        </div>
      )}

      {reader &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setReader(null);
            }}
          >
            <div
              className="calendar-modal d1-reader-modal"
              role="dialog"
              aria-modal="true"
              aria-label={reader.title}
            >
              <header className="calendar-modal-head">
                <span className="d1-reader-eyebrow">{reader.eyebrow}</span>
                <button
                  type="button"
                  className="calendar-modal-close"
                  aria-label="关闭完整记录"
                  onClick={() => setReader(null)}
                >
                  ×
                </button>
              </header>
              <h3 className="d1-reader-title">{reader.title}</h3>
              <div className="d1-reader-scroll">
                <p
                  className="d1-reader-body"
                  style={{ whiteSpace: "pre-wrap" }}
                >
                  {reader.content}
                </p>
              </div>
              {reader.footnote && (
                <footer className="d1-reader-foot">{reader.footnote}</footer>
              )}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}

export function CloudTasks() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const action = useRefresh(id);
  const [error, setError] = useState("");
  const query = useQuery({
    queryKey: ["tasks", user, id],
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("shared_tasks")
        .select("id,title,status")
        .eq("relationship_id", id)
        .order("created_at");
      if (error) throw error;
      return z
        .array(
          z.object({
            id: z.uuid(),
            title: z.string(),
            status: z.enum(["open", "done"]),
          }),
        )
        .parse(data);
    },
  });
  return (
    <div className="negotiation-page">
      <Link className="back" to={"/spaces/" + id}>
        <Icon name="back" size={16} /> 回到空间
      </Link>
      <h1>我们的约定</h1>
      <p>这些任务来自双方确认的同一版提案。</p>
      {(error || query.error) && <p role="alert">{error || "任务读取失败"}</p>}
      {query.isLoading && <Loading label="正在加载" />}
      {!query.isLoading && !query.error && !query.data?.length && (
        <div className="empty">
          <BrandIllustration name="shared-plans" />
          暂时没有来自协商提案的约定。
        </div>
      )}
      {query.data?.map((t) => (
        <label className="agreement-item checkbox" key={t.id}>
          <input
            type="checkbox"
            checked={t.status === "done"}
            onChange={async () => {
              try {
                await action({
                  action: "task",
                  taskId: t.id,
                  status: t.status === "done" ? "open" : "done",
                });
              } catch {
                setError("操作失败，请重试");
              }
            }}
          />
          {t.title}
        </label>
      ))}
    </div>
  );
}
