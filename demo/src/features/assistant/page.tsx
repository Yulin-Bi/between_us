import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
export function Assistant() {
  const { id } = useParams();
  const [message, setMessage] = useState("");
  const [sent, setSent] = useState(false);
  const [busy] = useState(false);
  return (
    <div className="assistant-page">
      <Link className="back" to={"/spaces/" + id}>
        <Icon name="back" size={17} /> 回到空间
      </Link>

      <small className="page-kicker">PRIVATE ASSISTANT</small>
      <h1>私人助手</h1>
      <p className="page-intro">
        私人助手只可使用你在当前空间授权的内容，不会读取对方笔记。
      </p>
      <div className="chat-empty">
        <BrandIllustration name="private-writing" />
        <span className="pill">{"演示 · 未调用 Mango"}</span>
        <h2>今天，想从哪里说起？</h2>
      </div>
      {sent && (
        <div className="chat-empty">
          <strong>{"演示提示"}</strong>
          <p>{"这里展示私人对话的位置。当前未调用模型，也未上传你的内容。"}</p>
        </div>
      )}
      <form
        className="chat-composer form"
        onSubmit={async (e) => {
          e.preventDefault();
          {
            setSent(true);
            setMessage("");
            return;
          }
        }}
      >
        <label>
          给私人助手的话
          <textarea
            required
            maxLength={2000}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="我想理一理最近的心情……"
          />
        </label>
        <Button disabled={busy || !message.trim()}>
          {busy ? "正在思考…" : "查看演示回复"}
        </Button>
      </form>
    </div>
  );
}
