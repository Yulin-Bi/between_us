import { useState, useEffect } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { DecisionHero } from "../../components/prototype";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import { supabase } from "../../lib/client";
import { BrandIllustration } from "../../components/brand/assets";
import { NegotiationProgress } from "./progress";
const topicSchema = z.object({
  id: z.uuid(),
  relationship_id: z.uuid(),
  created_by: z.uuid(),
  topic: z.string(),
  status: z.string(),
  current_version: z.number(),
});
const proposalSchema = z.object({
  id: z.uuid(),
  version: z.number(),
  title: z.string(),
  description: z.string(),
  rationale_public: z.string(),
  tasks_json: z.array(z.object({ title: z.string() })),
  status: z.enum(["pending", "agreed", "invalidated"]),
});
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
/** 状态色只在需要用户行动或正在处理时提示，其余保持安静。 */
export function stateTone(status: string) {
  if (["INVITED", "PROPOSAL_PENDING"].includes(status)) return " warm";
  if (["CANCELLED", "DECLINED", "EXPIRED", "FAILED"].includes(status))
    return " muted";
  if (["COLLECTING", "READY", "GENERATING"].includes(status)) return " blue";
  return "";
}
function useRefresh(scope: string) {
  const client = useQueryClient();
  useEffect(() => {
    if (!supabase) return;
    const refresh = () => {
      void client.invalidateQueries({ queryKey: ["negotiation"] });
      void client.invalidateQueries({ queryKey: ["tasks"] });
    };
    const channel = supabase
      .channel("negotiation-" + scope)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "negotiations" },
        refresh,
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "shared_tasks" },
        refresh,
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "proposal_votes" },
        refresh,
      )
      .subscribe((status) => {
        if (status === "SUBSCRIBED") refresh();
      });
    window.addEventListener("online", refresh);
    return () => {
      void supabase?.removeChannel(channel);
      window.removeEventListener("online", refresh);
    };
  }, [scope, client]);
  return async (body: Record<string, unknown>) => {
    const result = await invoke("negotiation", body);
    await client.invalidateQueries({ queryKey: ["negotiation"] });
    await client.invalidateQueries({ queryKey: ["tasks"] });
    return result;
  };
}
export function CloudNegotiations({ compose = false }: { compose?: boolean }) {
  const { id = "" } = useParams();
  const { user } = useApp();
  const action = useRefresh(id);
  const [topic, setTopic] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const navigateTo = useNavigate();
  const query = useQuery({
    queryKey: ["negotiation", "list", user, id],
    queryFn: async () => {
      const db = requireClient();
      const { data, error } = await db
        .from("negotiations")
        .select("id,relationship_id,created_by,topic,status,current_version")
        .eq("relationship_id", id)
        .order("created_at", { ascending: false });
      if (error) throw error;
      const topics = z.array(topicSchema).parse(data);
      if (!topics.length) return { topics, pendingId: null };
      // 「现在需要你做的事」要在列表里判断自己是否已经表过态。
      const { data: proposals, error: proposalError } = await db
        .from("proposals")
        .select("id,negotiation_id,version")
        .in(
          "negotiation_id",
          topics.map((t) => t.id),
        );
      if (proposalError) throw Error("建议读取失败");
      const current = new Map(
        z
          .array(
            z.object({
              id: z.uuid(),
              negotiation_id: z.uuid(),
              version: z.number(),
            }),
          )
          .parse(proposals)
          .filter((p) =>
            topics.some(
              (t) => t.id === p.negotiation_id && t.current_version === p.version,
            ),
          )
          .map((p) => [p.negotiation_id, p.id] as const),
      );
      const ids = [...current.values()];
      const { data: votes, error: voteError } = ids.length
        ? await db
            .from("proposal_votes")
            .select("proposal_id,user_id,decision")
            .in("proposal_id", ids)
        : { data: [], error: null };
      if (voteError) throw Error("确认状态读取失败");
      const voted = new Set(
        z
          .array(
            z.object({
              proposal_id: z.uuid(),
              user_id: z.uuid(),
              decision: z.string(),
            }),
          )
          .parse(votes)
          .filter((v) => v.user_id === user)
          .map((v) => v.proposal_id),
      );
      const pending = topics.find(
        (t) =>
          t.status === "PROPOSAL_PENDING" &&
          !voted.has(current.get(t.id) ?? ""),
      );
      // 对方发起、等我表态是否参与的议题，同样要在「现在需要你做的事」里出现。
      const invited = topics.find(
        (t) => t.status === "INVITED" && t.created_by !== user,
      );
      return {
        topics,
        pendingId: pending?.id ?? null,
        invitedId: invited?.id ?? null,
      };
    },
  });
  // 一起决定需要两个人：后端在接受发起前要求空间内正好有两位成员。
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
  const pendingTopic = query.data?.topics.find(
    (t) => t.id === query.data?.pendingId,
  );
  const invitedTopic = query.data?.topics.find(
    (t) => t.id === query.data?.invitedId,
  );
  const attention = pendingTopic ?? invitedTopic;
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
      {!compose && <small className="page-kicker">TOGETHER · DISCUSS</small>}
      <h1>{compose ? "你想商量什么？" : "一起决定"}</h1>
      <p className="page-intro">
        {compose
          ? "用一句话描述这次需要一起解决的事，之后可以各自补充想法。"
          : "把重要的事说清楚，不需要在同一刻就做出决定。"}
      </p>
      {!compose && <DecisionHero />}
      {compose && (
        <form
          className="topic-composer form"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await action({
                action: "start",
                relationshipId: id,
                topic,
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
          <label>
            商量的主题
            <input
              required
              maxLength={120}
              value={topic}
              placeholder="例如：周末一起做点什么？"
              onChange={(e) => setTopic(e.target.value)}
            />
          </label>
          <p className="help">
            发起议题不等于对方已经同意，对方可以自由选择是否参与。
          </p>
          {needsPeer && (
            <p className="privacy-footnote">
              <Icon name="lock" size={16} />
              这个空间目前只有你自己。先邀请对方加入，两个人都在之后才能发起一起决定。
            </p>
          )}
          <Button disabled={busy || !topic.trim() || needsPeer}>发起议题</Button>
        </form>
      )}
      {compose && (
        <div className="card step-card">
          <h2>接下来会发生什么？</h2>
          <div className="step-row">
            <span className="step-index active">1</span>
            <div>
              <strong>对方选择是否参与</strong>
              <p>通知对方有一件想商量的事，不展示你的私人记录。</p>
            </div>
          </div>
          <div className="step-row">
            <span className="step-index">2</span>
            <div>
              <strong>各自整理想法</strong>
              <p>按个人预设权限决定狗猫可以使用哪些内容。</p>
            </div>
          </div>
          <div className="step-row">
            <span className="step-index">3</span>
            <div>
              <strong>查看建议，双方决定</strong>
              <p>双方确认同一方案后才生成共同约定。</p>
            </div>
          </div>
        </div>
      )}
      {(error || query.error) && (
        <p role="alert">{error || "加载失败，请刷新重试"}</p>
      )}
      {query.isLoading && <Loading label="正在加载议题" />}
      {!compose && !query.isLoading && !query.error && (
        <>
          <div className="section-heading">
            <h2>现在需要你做的事</h2>
            <small>
              {attention ? "1 项待回应" : "目前没有待办"}
            </small>
          </div>
          {pendingTopic ? (
            <Link
              className="timeline-card tappable"
              to={"/negotiations/" + pendingTopic.id}
            >
              <span className="pill warm">等待你的决定</span>
              <h3>{pendingTopic.topic}</h3>
              <p>
                有一份共同建议。看看是否合适，或者告诉狗猫还想怎么调整。
              </p>
              <span className="source">
                查看这份建议
                <Icon name="next" size={17} />
              </span>
            </Link>
          ) : invitedTopic ? (
            <Link
              className="timeline-card tappable"
              to={"/negotiations/" + invitedTopic.id}
            >
              <span className="pill warm">等待你的参与</span>
              <h3>{invitedTopic.topic}</h3>
              <p>对方想和你商量这件事，参与与否由你自己决定。</p>
              <span className="source">
                看看这件事
                <Icon name="next" size={17} />
              </span>
            </Link>
          ) : (
            <div className="card">
              <p className="card-caption">没有需要你立即确认的议题。</p>
            </div>
          )}
          <div className="section-heading">
            <h2>全部商量</h2>
            <Link to={`/spaces/${id}/negotiations/new`}>
              <Icon name="plus" size={15} /> 发起
            </Link>
          </div>
          {!query.data?.topics.length && (
            <div className="empty">
              <h3>还没有议题</h3>
              <p>先写下想商量的事，再邀请对方自愿参与。</p>
            </div>
          )}
          {query.data?.topics.map((n) => (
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
          <p className="privacy-footnote">
            <Icon name="lock" size={16} />
            私人记录不会直接展示给对方；共享建议需要双方确认。
          </p>
        </>
      )}
    </div>
  );
}
export function CloudNegotiation() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const action = useRefresh(id);
  const [brief, setBrief] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const confirm = useConfirm();
  const query = useQuery({
    queryKey: ["negotiation", "detail", user, id],
    refetchInterval: 15000,
    queryFn: async () => {
      const db = requireClient();
      const [n, c, p] = await Promise.all([
        db
          .from("negotiations")
          .select("id,relationship_id,created_by,topic,status,current_version")
          .eq("id", id)
          .single(),
        db
          .from("negotiation_contributions")
          .select("private_draft,approved_at,revoked_at,consent_version")
          .eq("negotiation_id", id)
          .eq("user_id", user!)
          .maybeSingle(),
        db
          .from("proposals")
          .select("id,version,title,description,rationale_public,tasks_json,status")
          .eq("negotiation_id", id)
          .order("version", { ascending: true }),
      ]);
      if (n.error || c.error || p.error) throw Error("读取失败");
      const allProposals = z.array(proposalSchema).parse(p.data);
      const currentProposal =
        allProposals.find(
          (x) => x.version === topicSchema.parse(n.data).current_version,
        ) ?? allProposals[allProposals.length - 1];
      const votes = allProposals.length
        ? await db
            .from("proposal_votes")
            .select("proposal_id,user_id,decision")
            .in(
              "proposal_id",
              allProposals.map((x) => x.id),
            )
        : { data: [], error: null };
      if (votes.error) throw Error("投票读取失败");
      return {
        n: topicSchema.parse(n.data),
        c: z
          .object({
            private_draft: z.string(),
            approved_at: z.string().nullable(),
            revoked_at: z.string().nullable(),
            consent_version: z.number().nullable(),
          })
          .nullable()
          .parse(c.data),
        p: currentProposal,
        allProposals,
        votes: z
          .array(
            z.object({
              proposal_id: z.uuid(),
              user_id: z.uuid(),
              decision: z.enum(["accept", "reject", "revise"]),
            }),
          )
          .parse(votes.data),
      };
    },
  });
  const savedBrief = query.data?.c?.private_draft ?? "";
  const version = query.data?.n.current_version;
  useEffect(() => {
    setBrief(savedBrief);
  }, [version, savedBrief]);
  if (query.isLoading) return <Loading label="正在读取议题" />;
  if (query.error || !query.data)
    return <p role="alert">议题不存在、已退出空间或网络不可用。</p>;
  const { n, c, p, allProposals, votes } = query.data;
  const approved =
    !!c?.approved_at &&
    !c.revoked_at &&
    c.consent_version === n.current_version;
  const currentVotes = p ? votes.filter((v) => v.proposal_id === p.id) : [];
  const acceptedCount = currentVotes.filter(
    (v) => v.decision === "accept",
  ).length;
  const mineAccepted = currentVotes.some(
    (v) => v.user_id === user && v.decision === "accept",
  );
  const terminal = [
    "AGREED",
    "CANCELLED",
    "DECLINED",
    "EXPIRED",
    "FAILED",
  ].includes(n.status);
  const run = async (name: string, extra: Record<string, unknown> = {}) => {
    setBusy(true);
    setError("");
    try {
      await action({
        action: name,
        negotiationId: id,
        version: n.current_version,
        ...extra,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="negotiation-page">
      <div className="prototype-top">
        <Link
          className="back"
          to={"/spaces/" + n.relationship_id + "/negotiations"}
        >
          <Icon name="back" size={17} /> 全部商量
        </Link>
        <span className={"pill" + stateTone(n.status)}>
          {states[n.status] ?? n.status}
        </span>
      </div>
      <small className="page-kicker">OUR CONVERSATION</small>
      <h1>{n.topic}</h1>
      <p className="page-intro">
        不需要学习协商术语，当前需要你完成的事情会直接出现在这里。
      </p>
      <NegotiationProgress status={n.status} />
      <div className="section-heading">
        <h2>当前这一步</h2>
        <small>第 {n.current_version} 版</small>
      </div>
      {error && <p role="alert">{error}</p>}
      {n.status === "INVITED" && (
        <div className="timeline-card">
          <span className="pill warm">等待回应</span>
          <h3>这件事已发起</h3>
          <p>
            对方会看到议题名称，并自行决定是否参与。不需要催促，也无需重新确认自己的日记授权。
          </p>
          {n.created_by !== user ? (
            <Button disabled={busy} onClick={() => void run("join")}>
              我愿意参与讨论
            </Button>
          ) : (
            <p className="card-caption">
              对方的参与状态只由服务端确认，这里不会代替对方决定。
            </p>
          )}
        </div>
      )}
      {["COLLECTING", "READY"].includes(n.status) && (
        <div className="timeline-card">
          <span className={"pill" + (n.status === "READY" ? "" : " blue")}>
            {n.status === "READY" ? "双方已准备好" : "各自整理想法"}
          </span>
          <h3>
            {n.status === "READY"
              ? "一起看看有没有折中的办法"
              : "说说你希望怎样安排"}
          </h3>
          <p>
            {n.status === "READY"
              ? "你们都愿意参与。狗猫可以在各自有效授权范围内整理建议，最终仍由双方确认。"
              : "先写下自己愿意表达的部分；授权之前，这段内容不会用于生成任何共享建议。"}
          </p>
        </div>
      )}
      {["COLLECTING", "READY"].includes(n.status) && (
        <section className="negotiation-stage form">
          <label>
            我的想法
            <textarea
              maxLength={2000}
              value={brief}
              disabled={approved}
              onChange={(e) => setBrief(e.target.value)}
            />
          </label>
          {approved ? (
            <p>你已提交想法，等待双方就绪。</p>
          ) : (
            <>
              <div className="row negotiation-actions">
                <Button
                  variant="outline"
                  disabled={busy || !brief.trim()}
                  onClick={() => void run("draft", { brief })}
                >
                  保存草稿
                </Button>
                <Button
                  disabled={busy || !brief.trim()}
                  onClick={() => void run("approve", { brief, consent: true })}
                >
                  提交我的想法
                </Button>
              </div>
              <p className="negotiation-sharing-hint">
                提交后狗猫会用这段文字整理共同建议，建议可能反映你的偏好；提交前可随时只存草稿。
              </p>
            </>
          )}
          {n.status === "READY" && (
            <Button
              disabled={busy}
              onClick={() =>
                void run("generate", { requestId: crypto.randomUUID() })
              }
            >
              生成共同提案
            </Button>
          )}
        </section>
      )}
      {n.status === "GENERATING" && (
        <div className="timeline-card">
          <span className="pill blue">正在处理</span>
          <h3>建议正在生成</h3>
          <p role="status">
            你可以离开页面，稍后回来查看。生成任务由服务端受理，不依赖反复点击。
          </p>
          <Button
            disabled={busy}
            variant="outline"
            onClick={() =>
              void run("generate", { requestId: crypto.randomUUID() })
            }
          >
            超时后重试（至少等待 2 分钟）
          </Button>
        </div>
      )}
      {p && ["PROPOSAL_PENDING", "AGREED"].includes(n.status) && (
        <>
          <div className="timeline-card">
            <span className={"pill" + stateTone(n.status)}>
              {n.status === "AGREED"
                ? `双方已确认 · 第 ${p.version} 版`
                : `共同建议 · 第 ${p.version} 版`}
            </span>
            <h3>{p.title}</h3>
            <p>
              {p.description ||
                "双方找个彼此方便的时间，先确认需求，再一起决定。"}
            </p>
            {n.status === "AGREED" && (
              <p className="card-caption">
                这份共同建议已经得到双方认可，实际安排可以在「我们的约定」中查看。
              </p>
            )}
            {p.rationale_public && (
              <p className="card-caption">{p.rationale_public}</p>
            )}
            {!!p.tasks_json.length && (
              <ul className="proposal-tasks">
                {p.tasks_json.map((task, index) => (
                  <li key={index}>{task.title}</li>
                ))}
              </ul>
            )}
            {n.status === "PROPOSAL_PENDING" && (
              <>
                <div className="line" />
                <div className="row between">
                  <span className="source">
                    已同意：{acceptedCount} / 2
                  </span>
                  <span className="pill">只有双方同意才成为约定</span>
                </div>
              </>
            )}
          </div>
          {n.status === "AGREED" ? (
            <Link
              className="accepted-agreement-link"
              to={"/spaces/" + n.relationship_id + "/tasks"}
            >
              <Icon name="check" size={17} /> 查看我们的约定{" "}
              <Icon name="next" size={17} />
            </Link>
          ) : mineAccepted ? (
            <p className="privacy-footnote">
              <Icon name="check" size={16} />
              你已同意这一版，等待对方独立确认。
            </p>
          ) : (
            <>
              <div className="section-heading">
                <h2>这个安排你觉得怎样？</h2>
              </div>
              <div className="row">
                {(["accept", "revise"] as const).map((decision, i) => (
                  <Button
                    key={decision}
                    className="grow"
                    disabled={busy}
                    variant={i ? "outline" : "default"}
                    onClick={() =>
                      void run("vote", {
                        proposalId: p.id,
                        decision,
                        requestId: crypto.randomUUID(),
                      })
                    }
                  >
                    {i ? "想调整" : "愿意"}
                  </Button>
                ))}
              </div>
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() =>
                  void run("vote", {
                    proposalId: p.id,
                    decision: "reject",
                    requestId: crypto.randomUUID(),
                  })
                }
              >
                暂时不接受
              </Button>
            </>
          )}
          {n.status === "AGREED" && (
            <details className="negotiation-history">
              <summary>
                回看这次协商
                <Icon name="next" size={16} />
              </summary>
              <div className="history-panel">
                <p className="tiny-label">
                  经过 {n.current_version} 版讨论，双方在这一版达成一致；双方的想法互相不可见。
                </p>
                {c?.private_draft && (
                  <div className="history-brief">
                    <small>我当时提交的想法 · 仅自己可见</small>
                    <p>{c.private_draft}</p>
                  </div>
                )}
                {allProposals.length > 1 && (
                  <div className="history-versions">
                    {allProposals.map((prop) => (
                      <div className="history-version" key={prop.id}>
                        <span
                          className={
                            "pill" + (prop.status === "agreed" ? "" : " muted")
                          }
                        >
                          第 {prop.version} 版 ·{" "}
                          {prop.status === "agreed" ? "双方已确认" : "已被调整"}
                        </span>
                        <strong>{prop.title}</strong>
                        <p>{prop.description}</p>
                        <small>
                          {votes
                            .filter((v) => v.proposal_id === prop.id)
                            .map((v) => {
                              const who = v.user_id === user ? "你" : "对方";
                              const what =
                                v.decision === "accept"
                                  ? "愿意"
                                  : v.decision === "revise"
                                    ? "想调整"
                                    : "不接受";
                              return `${who}：${what}`;
                            })
                            .join(" · ") || "尚无人表态"}
                        </small>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </details>
          )}
        </>
      )}
      {["CANCELLED", "DECLINED", "EXPIRED", "FAILED"].includes(n.status) && (
        <div className="timeline-card">
          <span className="pill muted">已结束</span>
          <h3>这次商量暂时结束</h3>
          <p>
            {n.status === "DECLINED"
              ? "这一版建议没有通过。不想继续也没关系，之后可以新发起一个议题。"
              : "不想继续也没关系，之后可以新发起一个议题。"}
          </p>
        </div>
      )}
      {!terminal && (
        <>
          <div className="line" />
          <div className="row">
            {approved && (
              <Button
                disabled={busy}
                variant="outline"
                onClick={() => void run("revoke")}
              >
                撤销授权并使旧版失效
              </Button>
            )}
            <Button
              disabled={busy}
              variant="ghost"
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
              取消议题
            </Button>
          </div>
          <p className="note-footer">
            每个议题单独授权，撤销由服务端阻止后续数据处理与结果发布；改变分析权限请到「我的 → 狗猫与隐私权限」。
          </p>
        </>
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
        <Icon name="back" size={17} /> 回到空间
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
