import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import { BrandIllustration } from "../../components/brand/assets";
import { promo, promoChatHistory } from "../demo/promo-data";

type Message = { id: string; role: "user" | "assistant"; content: string };

const suggestions = [
  "今天有点累，想说说",
  "帮我理一理最近的情绪",
  "有件事，我还没想清楚",
];

/** 演示回复：不调用任何模型，只是把「私人助手会怎么回应」示意出来。 */
const demoReplies = [
  [
    "我在。先不用急着把它说清楚，想到哪儿说到哪儿就好。",
    "",
    "如果愿意，可以从今天最消耗你的那件小事开始。",
    "",
    "（演示模式下不会真的调用 Mango，这条回复是本地示例。）",
  ].join("\n"),
  [
    "听起来是那种一直绷着的累。先把最难的那一刻说具体一点：当时你在做什么，身边有谁？",
    "",
    "我不急着给建议，先陪你把它讲完。",
    "",
    "（演示模式：这条回复是本地示例，不会发送到任何服务。）",
  ].join("\n"),
  [
    "我记下了。等你想接着聊的时候，我们可以从「明天想怎么过」开始。",
    "",
    "（演示模式：这条回复是本地示例，不会发送到任何服务。）",
  ].join("\n"),
];

export function Assistant() {
  const { id = "" } = useParams();
  const [messages, setMessages] = useState<Message[]>(() =>
    promo ? promoChatHistory : [],
  );
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const historyRef = useRef<HTMLElement>(null);

  useEffect(() => () => clearTimeout(timer.current), []);

  const send = (value: string) => {
    const content = value.trim();
    if (!content || busy) return;
    setMessages((current) => [
      ...current,
      { id: crypto.randomUUID(), role: "user", content },
    ]);
    setText("");
    setBusy(true);
    timer.current = setTimeout(() => {
      setMessages((current) => {
        const replies = current.filter((m) => m.role === "assistant").length;
        return [
          ...current,
          {
            id: crypto.randomUUID(),
            role: "assistant",
            content: demoReplies[Math.min(replies, demoReplies.length - 1)],
          },
        ];
      });
      setBusy(false);
    }, 700);
  };

  const reset = () => {
    clearTimeout(timer.current);
    setMessages([]);
    setText("");
    setBusy(false);
  };

  const empty = !messages.length && !busy;

  useEffect(() => {
    const list = historyRef.current;
    if (!list) return;
    list.scrollTo({ top: list.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  return (
    <div className="assistant-page chat-stream-page">
      <div className="chat-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> 回到空间
        </Link>
        <div className="chat-actions">
          <button
            type="button"
            className="chat-icon-action"
            aria-label="新建对话"
            title="新建对话"
            onClick={reset}
          >
            <Icon name="plus" size={19} />
          </button>
          <button
            type="button"
            className="chat-icon-action"
            aria-label="会话记录"
            title="演示模式不保存会话记录"
            disabled
          >
            <Icon name="chat" size={19} />
          </button>
        </div>
      </div>
      <header className="chat-heading">
        <small className="page-kicker">PRIVATE ASSISTANT</small>
        <h1>私人助手</h1>
      </header>

      <p className="sr-only" role="status" aria-live="polite">
        {busy ? "Mango 正在回复" : ""}
      </p>

      <section
        ref={historyRef}
        className={`chat-history${empty ? " has-empty" : ""}`}
        aria-label="私人对话"
        aria-busy={busy}
      >
        {empty && (
          <div className="chat-empty">
            <BrandIllustration name="private-writing" />
            <h2>想从哪里说起？</h2>
            <div className="chat-suggests">
              {suggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => send(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message) => (
          <article
            key={message.id}
            className={`chat-message chat-${message.role}`}
          >
            <div className="chat-bubble">
              <p style={{ whiteSpace: "pre-wrap" }}>{message.content}</p>
            </div>
          </article>
        ))}
        {busy && (
          <article className="chat-message chat-assistant is-live">
            <div className="chat-bubble">
              <Loading compact label="Mango 正在想" />
            </div>
          </article>
        )}
      </section>

      <form
        className="chat-composer"
        onSubmit={(event) => {
          event.preventDefault();
          send(text);
        }}
      >
        <textarea
          rows={1}
          aria-label="给私人助手的话"
          placeholder="想和 Mango 聊聊……"
          enterKeyHint="send"
          required
          maxLength={2000}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <button
          type="submit"
          className="chat-send"
          aria-label="发送"
          disabled={!text.trim() || busy}
        >
          <Icon name="send" size={19} weight="fill" />
        </button>
      </form>
    </div>
  );
}
