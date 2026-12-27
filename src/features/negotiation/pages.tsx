import { useState, useEffect, useRef, type PointerEvent } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { SheetModal } from "../../components/ui/sheet-modal";
import { useSpaces } from "../spaces/service";
import { useRealtimeActive } from "../../lib/realtime-active";
import { watchRealtimeQueries } from "../../lib/realtime-postgres";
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
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { supabase } from "../../lib/client";
import { BrandIllustration } from "../../components/brand/assets";

import {
  currentProposalOf,
  topicSchema,
  negotiationDetailSchema,
} from "./schema";
import { BriefEditor, type DraftEdit } from "./brief-editor";
import { BriefHistory, SubmittedSharing, type ShareKind } from "./brief-sharing";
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

export function formatGenerationError(err: unknown): string {
  const raw = err instanceof Error ? err.message.trim() : "";
  if (raw.includes("隐私")) {
    return "共同建议未通过隐私核对，双方想法已保留，可先撤回微调想法或稍后重试。";
  }
  if (raw.includes("超时") || /\bAI_TIMEOUT\b/i.test(raw)) {
    return "生成共同建议超时了，双方提交的想法已保留，请点击重试。";
  }
  if (raw.includes("繁忙") || /\bAI_BUSY\b/i.test(raw)) {
    return "Mango 现在有点忙，双方提交的想法已保留，请稍后重试。";
  }
  if (
    raw.includes("过于频繁") ||
    raw.includes("额度") ||
    /\bRATE_LIMITED\b/i.test(raw)
  ) {
    return "当前操作较频繁或今日额度已用完，双方想法已保留，请稍后重试。";
  }
  if (
    raw.includes("状态已变化") ||
    /\b(STALE_CONTEXT|CONFLICT)\b/i.test(raw)
  ) {
    return "协商状态刚刚有变化，已为你刷新，请稍后查看或重试。";
  }
  if (raw.includes("账号已切换")) {
    return "账号已切换，请重新操作。";
  }
  return "上次没有生成共同建议，双方提交的想法已保留，可以点击重试。";
}

function useRefresh(scope: string, detail = false) {
  const { user } = useApp();
  const client = useQueryClient();
  const active = useRealtimeActive();
  useEffect(() => {
    if (!active || !supabase || !detail || !user || !scope) return;
    return watchRealtimeQueries(
      supabase, client, user,
      [{ table: "negotiations", filter: "id=eq." + scope }],
      [
        ["negotiation", "detail", user, scope],
        ["space-summary", user],
      ],
      { refreshOnOnline: true },
    );
  }, [active, scope, client, detail, user]);
  return async (body: Record<string, unknown>) => {
    const result = await invoke("negotiation", body, user);
    void client.invalidateQueries({ queryKey: ["space-summary", user] });
    await client.invalidateQueries({ queryKey: ["negotiation"] });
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
  const pendingStart = useRef<{ key: string; requestId: string } | null>(null);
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
              const text = topic.trim();
              if (busy || !text || needsPeer) return;
              setBusy(true);
              try {
                // The server uses requestId as the topic ID. A lost reply may
                // already have created the invitation on both devices.
                const key = JSON.stringify([user, id, text]);
                if (pendingStart.current?.key !== key)
                  pendingStart.current = { key, requestId: crypto.randomUUID() };
                await action({
                  action: "start",
                  relationshipId: id,
                  topic: text,
                  requestId: pendingStart.current.requestId,
                });
                pendingStart.current = null;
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
                disabled={busy}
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
                  disabled={!topic.trim() || needsPeer}
                  loading={busy}
                >
                  发起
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

export type ProposalSummaryItem = z.infer<
  typeof negotiationDetailSchema
>["proposals"][number];
export type ProposalVoteItem = z.infer<
  typeof negotiationDetailSchema
>["votes"][number];

export function proposalVersionTag(
  proposal: ProposalSummaryItem,
  votes: ProposalVoteItem[],
  currentProposalId?: string,
): string {
  if (proposal.status === "agreed") return "已采纳";
  if (
    votes.some(
      (v) => v.proposal_id === proposal.id && v.decision === "revise",
    )
  ) {
    return "已请求调整";
  }
  if (
    votes.some(
      (v) => v.proposal_id === proposal.id && v.decision === "reject",
    )
  ) {
    return "未通过";
  }
  if (proposal.id === currentProposalId || proposal.status === "pending") {
    return "当前版本";
  }
  return "已请求调整";
}

export function ProposalHistoryComparison({
  proposals,
  votes,
  currentProposalId,
}: {
  proposals: ProposalSummaryItem[];
  votes: ProposalVoteItem[];
  currentProposalId?: string;
}) {
  if (proposals.length < 2) return null;
  const ordered = [...proposals].sort((a, b) => a.version - b.version);
  return (
    <details className="d1-brief-ref" style={{ marginTop: 12 }}>
      <summary>
        <span className="d1-brief-ref-label">
          <Icon name="scroll" size={14} />
          <span>查看历版共同建议对比（共 {ordered.length} 版）</span>
        </span>
        <Icon name="next" size={13} className="d1-brief-chevron" />
      </summary>
      <div
        className="d1-brief-ref-body"
        style={{
          maxHeight: "48dvh",
          display: "flex",
          flexDirection: "column",
          gap: 10,
        }}
      >
        {ordered.map((item) => {
          const tag = proposalVersionTag(item, votes, currentProposalId);
          const highlight = tag === "已采纳" || tag === "当前版本";
          return (
            <section
              key={item.id}
              style={{
                padding: "10px 12px",
                borderRadius: 12,
                background: "var(--surface)",
                border: "0.5px solid var(--art-hairline)",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  marginBottom: 4,
                }}
              >
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 650,
                    color: "var(--secondary)",
                  }}
                >
                  第 {item.version} 版
                </span>
                <span
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    height: 20,
                    padding: "0 8px",
                    borderRadius: 999,
                    fontSize: 11,
                    fontWeight: 620,
                    background: highlight
                      ? "var(--d1-btn-bg-flat)"
                      : "var(--surface-subtle)",
                    color: highlight
                      ? "var(--d1-btn-ink)"
                      : "var(--secondary)",
                    border: highlight
                      ? "0.5px solid var(--d1-btn-border)"
                      : "0.5px solid var(--art-hairline)",
                  }}
                >
                  {tag}
                </span>
              </div>
              <strong
                style={{
                  display: "block",
                  fontSize: 14,
                  lineHeight: 1.45,
                  color: "var(--text)",
                  marginBottom: item.description ? 4 : 0,
                }}
              >
                {item.title}
              </strong>
              {item.description && (
                <p
                  className="brief-copy"
                  style={{ margin: 0, fontSize: 13, lineHeight: 1.6 }}
                >
                  {item.description}
                </p>
              )}
              {item.tasks_json.length > 0 && (
                <ol
                  style={{
                    margin: "6px 0 0",
                    paddingLeft: 18,
                    fontSize: 12.5,
                    lineHeight: 1.55,
                    color: "var(--secondary)",
                  }}
                >
                  {item.tasks_json.map((step, idx) => (
                    <li key={`${idx}-${step.title}`}>{step.title}</li>
                  ))}
                </ol>
              )}
            </section>
          );
        })}
      </div>
    </details>
  );
}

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
  return <NegotiationDetail key={user + ":" + id} id={id} user={user} />;
}

function NegotiationDetail({ id, user }: { id: string; user: string | null }) {
  const client = useQueryClient();
  const visibilityEpoch = useRef(0);
  const action = useRefresh(id, true);
  const [edit, setEdit] = useState<
    | (DraftEdit & {
        scope: string;
        revision?: string;
      })
    | null
  >(null);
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
  const scope = [user, id, version].join(":");
  const revision = query.data?.c?.brief_revision;
  const local = edit?.scope === scope ? edit : null;
  const brief = local?.text ?? savedBrief;
  const submitted = query.data?.contributionVersions.find(
    (v) => v.version === version,
  );
  const draftApproved =
    !!query.data?.c?.approved_at &&
    !query.data.c.revoked_at &&
    query.data.c.consent_version === version;
  const matches =
    !!local &&
    (local.confirmed !== undefined
      ? (submitted?.brief === local.confirmed.trim() &&
          submitted.original_brief === local.text.trim()) ||
        (!draftApproved && local.confirmed === savedBrief)
      : brief === savedBrief);
  const conflict = !!local && local.revision !== revision && !matches;
  const draftShare: ShareKind =
    local && local.revision === revision ? local.share : "private";
  const resolveDraft = (keepLocal: boolean) => {
    setError("");
    setEdit(
      keepLocal
        ? {
            scope,
            revision,
            text: brief,
            confirmed: local?.confirmed,
            referenceContext: local?.referenceContext,
            share: "private",
          }
        : null,
    );
  };
  useEffect(() => {
    // Retire a matching write. A competing update must preserve both local texts.
    setEdit((current) =>
      current?.scope === scope && (current.revision === revision || !matches)
        ? current
        : null,
    );
  }, [scope, matches, revision]);
  useEffect(() => {
    setReader(null);
  }, [
    id,
    version,
    user,
    revision,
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
  const [generationError, setGenerationError] = useState<{
    key: string;
    message: string;
  } | null>(null);
  const [generating, setGenerating] = useState<string | null>(null);
  const retryRequired = query.data?.n.retry_required === true;
  const requestGeneration = async (manual = false) => {
    if (!version || generating === generationKey) return;
    const current = sessionGuard(user);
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
    } catch (e) {
      // A lost response can mean the peer won or that the result was already saved.
      if (!current()) return;
      setGenerationError({
        key: generationKey,
        message: formatGenerationError(e),
      });
      void query.refetch();
    } finally {
      window.clearTimeout(timer);
      if (current()) {
        setGenerating((active) => (active === generationKey ? null : active));
      }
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

  if (query.isLoading) return <Loading variant="detail" label="正在读取议题" />;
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
  const sharedKind: ShareKind =
    n.shareable && approved && c.share_with_peer
      ? c.share_original
        ? "original"
        : "confirmed"
      : "private";
  const peerName = peerBrief.peerName || "对方";
  const toggleShareBrief = async (next: ShareKind) => {
    if (!approved || !c || sharing || !n.shareable) return;
    const current = sessionGuard(user);
    setSharing(true);
    setError("");
    try {
      const db = requireClient();
      const res = await forOwner(
        db,
        user,
        db.rpc("set_negotiation_share_version", {
          p_negotiation_id: id,
          p_version: n.current_version,
          p_revision: c.brief_revision,
          p_kind: next,
        }),
      );
      if (res.error) throw res.error;
    } catch {
      if (current()) setError("未确认分享状态，正在重新读取");
    } finally {
      if (current()) await query.refetch();
      if (current()) setSharing(false);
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
    const current = sessionGuard(user);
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
      if (!current()) return;
      setError(e instanceof Error ? e.message : "操作失败");
      if (name === "approve" || name === "draft") void query.refetch();
    } finally {
      if (current()) setBusy(false);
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
  const waitingForPeerRevision =
    n.status === "COLLECTING" &&
    !!previousProposal &&
    !iRequestedRevision &&
    approved;
  const revisingBrief =
    n.status === "COLLECTING" && !approved && !!previousProposal;

  const revokeBrief = async () => {
    if (busy || sharing) return;
    const current = sessionGuard(user);
    const ok = await confirm(
      "撤回后双方会回到整理想法阶段，你可以修改并重新提交，对方也可以更新想法；已分享给对方的稿件也会停止分享。",
      "撤回并修改我的想法？",
    );
    if (!ok || !current()) return;
    setGenerationError(null);
    await run("revoke");
  };

  const rubberband = (offset: number, dim: number, factor = 0.26) =>
    (offset * dim * factor) / (dim + factor * Math.abs(offset));

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, a, textarea, input, summary"))
      return;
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

  const history = [...contributionVersions].sort(
    (a, b) => b.version - a.version,
  );
  // Older detail responses may only contain the submitted text on the contribution.
  if (approved && !submitted)
    history.unshift({
      version: n.current_version,
      brief: c.private_draft,
      created_at: c.approved_at ?? "",
    });
  const latestBrief = history[0]?.brief ?? "";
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
          title: `${peerName}分享的想法`,
          content: peerBrief.brief!,
          footnote: `${peerName}选择了这段话与你分享。`,
        }
      : readerKey === "mine" && latestBrief
        ? {
            eyebrow: "第 2 步 · 历次想法",
            title: "我的想法",
            content: latestBrief,
            footnote:
              sharedKind !== "private"
                ? `当前分享给${peerName}：${sharedKind === "original" ? "原稿" : "确认稿"}`
                : "当前仅自己可见",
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
              <span>本轮分享</span>
              <strong>
                {sharedKind === "private"
                  ? "未向对方分享"
                  : sharedKind === "original"
                    ? "原稿"
                    : "确认稿"}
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
          ? revisingBrief
            ? "调整你的完整想法"
            : "各自整理想法"
          : "双方的想法记录",
      badge: approved
        ? "已提交"
        : n.status === "COLLECTING"
          ? "待提交"
          : "仅自己可见",
      body: (
        <>
          {n.status === "COLLECTING" && !approved ? (
            <>
              {previousProposal && (
                <>
                  <p className="d1-step-lead" style={{ marginBottom: 10 }}>
                    调整你的完整想法（保留你仍想坚持的条件），重新提交后会生成新一版共同建议。
                  </p>
                  <details className="d1-brief-ref" style={{ marginBottom: 12 }}>
                    <summary>
                      <span className="d1-brief-ref-label">
                        <Icon name="scroll" size={14} />
                        <span>
                          对照上一版共同建议（第 {previousProposal.version} 版）
                        </span>
                      </span>
                      <Icon name="next" size={13} className="d1-brief-chevron" />
                    </summary>
                    <div className="d1-brief-ref-body">
                      <strong style={{ display: "block", marginBottom: 4 }}>
                        {previousProposal.title}
                      </strong>
                      {previousProposal.description && (
                        <p className="brief-copy" style={{ margin: 0 }}>
                          {previousProposal.description}
                        </p>
                      )}
                      {previousProposal.tasks_json.length > 0 && (
                        <ol
                          style={{
                            margin: "8px 0 0",
                            paddingLeft: 18,
                            fontSize: 13,
                            lineHeight: 1.55,
                            color: "var(--secondary)",
                          }}
                        >
                          {previousProposal.tasks_json
                            .slice(0, 5)
                            .map((step, idx) => (
                              <li key={`${idx}-${step.title}`}>{step.title}</li>
                            ))}
                        </ol>
                      )}
                    </div>
                  </details>
                </>
              )}
              <BriefEditor
                key={[scope, revision, conflict].join(":")}
                user={user}
                negotiationId={id}
                topic={n.topic}
                version={n.current_version}
                revision={revision}
                text={brief}
                confirmed={local?.confirmed}
                referenceContext={local?.referenceContext}
                name={peerName}
                share={draftShare}
                shareable={n.shareable}
                busy={busy || sharing}
                conflict={conflict}
                savedBrief={savedBrief}
                onEdit={(update) => {
                  setError("");
                  setEdit({ scope, revision, ...update });
                }}
                resolveDraft={resolveDraft}
                onRefresh={() => {
                  void query.refetch();
                }}
                run={run}
              />
            </>
          ) : latestBrief ? (
            <div key={c?.brief_revision} className="d1-brief-stack">
              {waitingForPeerRevision && (
                <div className="d1-brief-private-note">
                  <span>
                    {peerName}
                    想调整一些想法，等对方重新提交后会自动生成新的共同建议。
                  </span>
                </div>
              )}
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
                  <p className="d1-brief-excerpt">{latestBrief}</p>
                </button>
                <SubmittedSharing
                  key={[scope, revision, sharedKind, n.shareable].join(":")}
                  texts={{
                    confirmed: latestBrief,
                    original: submitted?.original_brief,
                  }}
                  name={peerName}
                  kind={sharedKind}
                  disabled={!approved || busy || sharing || !n.shareable}
                  save={toggleShareBrief}
                />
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
              ) : !waitingForPeerRevision ? (
                <div className="d1-brief-private-note">
                  <span>
                    {!peerBrief.hasSubmitted && n.status === "COLLECTING"
                      ? `你已提交想法，等待${peerName}完成整理。`
                      : `${peerName}已完成整理 · 未分享稿件`}
                  </span>
                </div>
              ) : null}

              {n.status === "COLLECTING" && approved && (
                <Button
                  type="button"
                  variant="outline"
                  className="d1-step-outline-btn"
                  disabled={busy || sharing}
                  onClick={() => void revokeBrief()}
                >
                  撤回并修改我的想法
                </Button>
              )}
            </div>
          ) : (
            <div className="d1-brief-private-note">
              <span>等待双方加入后各自写下想法。</span>
            </div>
          )}
          {history.length > 0 && (history.length > 1 || !approved) && (
            <button
              type="button"
              className="d1-brief-history-trigger"
              onClick={() => setReader("mine")}
            >
              <Icon name="clock" size={14} />
              <span>回看我的想法记录（{history.length} 版）</span>
              <Icon name="next" size={13} />
            </button>
          )}
        </>
      ),
    },
    {
      key: "proposal",
      title: p?.title ?? "共同建议",
      badge: p ? `共同建议 · 第 ${p.version} 版` : "待生成",
      body:
        n.status === "READY" &&
        generating !== generationKey &&
        (retryRequired || generationError?.key === generationKey) ? (
          <div className="negotiation-generating">
            <p role="status">
              {generationError?.key === generationKey
                ? generationError.message
                : "上次没有生成共同建议，双方提交的想法已保留。"}
            </p>
            <Button
              disabled={busy}
              onClick={() => void requestGeneration(true)}
            >
              重新生成共同建议
            </Button>
            <Button
              type="button"
              variant="outline"
              className="d1-step-outline-btn"
              disabled={busy || sharing}
              onClick={() => void revokeBrief()}
            >
              撤回并修改我的想法
            </Button>
          </div>
        ) : n.status === "READY" || n.status === "GENERATING" ? (
          <div className="negotiation-generating">
            <Loading
              variant="spinner"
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
            {p.tasks_json.length > 0 && (
              <ol
                style={{
                  margin: "10px 0 4px",
                  paddingLeft: 18,
                  fontSize: 13.5,
                  lineHeight: 1.55,
                  color: "var(--secondary)",
                }}
              >
                {p.tasks_json.slice(0, 5).map((step, idx) => (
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
            <p className="d1-step-proposal-body" style={{ marginTop: 8 }}>
              {p.description ||
                "双方找个彼此方便的时间，先确认需求，再一起决定。"}
            </p>
            {p.tasks_json.length > 0 && (
              <ol
                style={{
                  margin: "8px 0 6px",
                  paddingLeft: 18,
                  fontSize: 13.5,
                  lineHeight: 1.55,
                  color: "var(--secondary)",
                }}
              >
                {p.tasks_json.slice(0, 5).map((step, idx) => (
                  <li key={`${idx}-${step.title}`}>{step.title}</li>
                ))}
              </ol>
            )}
            {p.rationale_public && (
              <p className="tiny-label" style={{ marginTop: 6 }}>
                考虑说明：{p.rationale_public}
              </p>
            )}
            <button
              type="button"
              className="text-action"
              style={{ marginTop: 6 }}
              onClick={() => setReader("proposal")}
            >
              查看完整建议
            </button>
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
                to={"/spaces/" + n.relationship_id + "/tasks?tab=negotiation"}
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
      {approved && conflict && (
        <details className="d1-brief-ref" style={{ marginBottom: 12 }}>
          <summary>
            <span className="d1-brief-ref-label">
              <Icon name="scroll" size={14} />
              <span>另一处已提交想法，查看本机未保存的输入</span>
            </span>
            <Icon name="next" size={13} className="d1-brief-chevron" />
          </summary>
          <p className="brief-copy d1-brief-ref-body">{brief}</p>
          {local?.confirmed && (
            <p className="brief-copy d1-brief-ref-body">{local.confirmed}</p>
          )}
        </details>
      )}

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

      {allProposals.length >= 2 && (
        <ProposalHistoryComparison
          proposals={allProposals}
          votes={votes}
          currentProposalId={p?.id}
        />
      )}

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

      <SheetModal
        open={!!reader}
        onClose={() => setReader(null)}
        variant="sheet"
        title={reader?.title ?? ""}
        subtitle={reader?.eyebrow}
        closeLabel="关闭完整记录"
        className="d1-reader-modal"
        footer={
          reader?.footnote ? (
            <footer className="d1-reader-foot">{reader.footnote}</footer>
          ) : undefined
        }
      >
        {reader && (
          <div className="d1-reader-scroll">
            {readerKey === "mine" ? (
              <BriefHistory versions={history} />
            ) : (
              <p className="d1-reader-body" style={{ whiteSpace: "pre-wrap" }}>
                {reader.content}
              </p>
            )}
          </div>
        )}
      </SheetModal>
    </div>
  );
}
