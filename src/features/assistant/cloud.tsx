import { Icon } from "../../components/ui/icons";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { BrandIllustration } from "../../components/brand/assets";
import { compareMessages } from "./message-order";
export function CloudAssistant() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const client = useQueryClient();
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const key = ["chat", user, id];
  const query = useQuery({
    queryKey: key,
    queryFn: async () => {
      const db = requireClient();
      const { data: threads, error: threadError } = await db
        .from("agent_threads")
        .select("id")
        .eq("relationship_id", id)
        .eq("owner_id", user!)
        .order("created_at", { ascending: false })
        .limit(1);
      if (threadError) throw threadError;
      const threadId = z
        .array(z.object({ id: z.uuid() }))
        .parse(threads)[0]?.id;
      if (!threadId) return { threadId: undefined, messages: [] };
      const { data, error } = await db
        .from("agent_messages")
        .select("id,role,content,created_at")
        .eq("thread_id", threadId)
        .eq("owner_id", user!)
        .eq("relationship_id", id)
        .order("created_at", { ascending: false })
        .limit(50);
      if (error) throw error;
      return {
        threadId,
        messages: z
          .array(
            z.object({
              id: z.uuid(),
              role: z.enum(["user", "assistant"]),
              content: z.string(),
              created_at: z.string(),
            }),
          )
          .parse(data)
          .sort(compareMessages),
      };
    },
  });
  return (
    <div className="assistant-page">
      <Link className="back" to={"/spaces/" + id}>
        <Icon name="back" size={17} /> 回到空间
      </Link>
      <h1>私人助手</h1>
      <p>
        仅使用本人当前空间记录；对方无法看到这段对话。狗猫
        不诊断、不裁决，不替你发送任何内容。
      </p>
      {query.isLoading && <Loading label="正在恢复私人会话" />}
      {query.error && <p role="alert">会话读取失败，请刷新重试。</p>}
      {!query.isLoading && !query.error && !query.data?.messages.length && <div className="chat-empty"><BrandIllustration name="private-writing" /><h2>想从哪里说起？</h2><p>可以先整理自己的需要，再决定要不要与对方商量。</p></div>}
      <section className="chat-history" aria-label="私人对话">
      {query.data?.messages.map((m) => (
        <article className={`chat-message chat-${m.role}`} key={m.id}>
          <header><strong>{m.role === "user" ? "我" : "私人助手 · 狗猫"}</strong><time dateTime={m.created_at}>{new Date(m.created_at).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</time></header>
          <p>{m.content}</p>
        </article>
      ))}
      </section>
      {error && <p role="alert">{error}</p>}
      <form
        className="chat-composer form"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await invoke("personal-agent", {
              relationshipId: id,
              threadId: query.data?.threadId,
              message,
              consent: true,
            });
            setMessage("");
            await client.invalidateQueries({ queryKey: key });
          } catch (e) {
            setError(e instanceof Error ? e.message : "发送失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          给私人助手的话
          <textarea
            aria-label="给私人助手的话"
            required
            maxLength={2000}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
          />
        </label>
        <Button disabled={busy || !message.trim() || query.isLoading || !!query.error}>
          {busy ? "狗猫正在思考…" : "发送"}
        </Button>
        <small>这段对话仅你可见。发送的文字会由模型处理；不会自动附带私人笔记。</small>
      </form>
    </div>
  );
}
