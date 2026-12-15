import { useEffect, useRef, useState } from "react";
import { agentServerUrl, requireClient } from "../../../lib/api";
import { ownerSession } from "../../../lib/session-boundary";
import "./model-settings.css";

export type Selection = { ticket: string; expiresAt: number };
const storageKey = (owner: string) => "assistant-model:" + owner;
const expired = { ticket: "", expiresAt: 0 };

export function readSelection(owner: string | null): Selection | null {
  if (!owner) return null;
  let raw: string | null;
  try {
    raw = sessionStorage.getItem(storageKey(owner));
  } catch {
    // Storage-disabled tabs cannot connect a personal key.
    return null;
  }
  if (!raw) return null;
  try {
    const saved = JSON.parse(raw);
    if (typeof saved?.ticket === "string" && typeof saved.expiresAt === "number")
      return saved;
    return expired;
  } catch {
    return expired;
  }
}

export function ModelSettings({
  owner, busy, value, onSelect,
}: {
  owner: string;
  busy: boolean;
  value: Selection | null;
  onSelect: (next: Selection | null) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [personal, setPersonal] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function save() {
    if (working || busy) return;
    if (!personal && !value) {
      dialog.current?.close();
      return;
    }
    setError("");
    setWorking(true);
    const action = new AbortController();
    controller.current = action;
    const timeout = setTimeout(() => action.abort(), 14000);
    try {
      const api = agentServerUrl("/v1/personal-agent/key");
      if (!api || new URL(api).protocol !== "https:") throw Error("请使用安全连接设置个人 Key");
      const { current, token } = await ownerSession(requireClient(), owner);
      const post = (url: string, body: string, type: string) => fetch(url, {
        method: "POST", redirect: "error", cache: "no-store", signal: action.signal,
        headers: { Authorization: "Bearer " + token, "Content-Type": type }, body,
      });
      let next: Selection | null = null;
      if (personal) {
        const raw = input.current?.value.trim() ?? "";
        if (!/^sk-[A-Za-z0-9_-]{16,192}$/.test(raw)) throw Error("请填写完整的 DeepSeek API Key");
        const res = await post(api, raw, "text/plain");
        const data = await res.json().catch(() => null);
        if (!res.ok || typeof data?.ticket !== "string" || typeof data.expiresAt !== "number") {
          if (data?.detail === "KEY_INVALID") throw Error("Key 无效或没有权限，请检查后重新输入");
          if (data?.detail === "MODEL_UNAVAILABLE") throw Error("这个 Key 目前无法使用 DeepSeek Flash");
          throw Error("连接测试失败，请检查登录状态或稍后再试");
        }
        next = { ticket: data.ticket, expiresAt: data.expiresAt };
      }
      if (!current() || action.signal.aborted) return;
      if (value?.ticket) {
        const removed = await post(api + "/remove", JSON.stringify({ ticket: value.ticket }), "application/json");
        if (!removed.ok) throw Error("原连接尚未解除，请稍后重试");
      }
      if (!current() || action.signal.aborted) return;
      try {
        if (next) sessionStorage.setItem(storageKey(owner), JSON.stringify(next));
        else sessionStorage.removeItem(storageKey(owner));
      } catch {
        throw Error("请允许此页面使用会话存储后再试");
      }
      onSelect(next);
      dialog.current?.close();
    } catch (e) {
      setError(e instanceof Error && e.name === "Error" ? e.message : "连接未完成，请稍后重试");
    } finally {
      clearTimeout(timeout);
      if (input.current) input.current.value = "";
      setWorking(false);
    }
  }

  return <>
    <button type="button" aria-label="模型设置" aria-haspopup="dialog" title="模型设置"
      className="assistant-model-button" disabled={busy}
      onClick={() => {
        setPersonal(!!value);
        setError("");
        dialog.current?.showModal();
      }}>
      {value ? "个人 Key" : "知间模型"}
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>
    </button>
    <dialog ref={dialog} className="assistant-model-dialog" aria-labelledby="model-title"
      onCancel={(e) => { if (working) e.preventDefault(); }}
      onClose={() => { if (input.current) input.current.value = ""; }}>
      <div className="model-heading">
        <h2 id="model-title">模型设置</h2>
        <button type="button" disabled={working} aria-label="关闭模型设置" onClick={() => dialog.current?.close()}>×</button>
      </div>
      <p>仅影响你在私人助手里发送的新消息。</p>
      <fieldset disabled={working}>
        <legend>选择模型来源</legend>
        <label className="model-source">
          <input type="radio" name="model-source" checked={!personal} onChange={() => { setPersonal(false); setError(""); }} />
          <span><b>使用知间模型</b><small>不设每日次数上限，高峰时自动排队。</small></span>
        </label>
        <label className="model-source">
          <input type="radio" name="model-source" checked={personal} onChange={() => { setPersonal(true); setError(""); }} />
          <span><b>使用个人 DeepSeek Key</b><small>使用个人额度，单独排队，共享服务器处理能力。</small></span>
        </label>
        {personal && <div className="model-secret">
          {value && <p>{Date.now() >= value.expiresAt ? "已过期，请重新连接。" : "已选择个人 Key，可在下方更换。"}</p>}
          <label>DeepSeek Flash · API Key
            <input ref={input} type="password" autoComplete="off" spellCheck={false} maxLength={195} placeholder="sk-…" />
          </label>
          <p>请使用本人获准使用的专用 Key。知间服务端临时解密并转发本轮对话和已授权记忆，费用由你的 DeepSeek 账号承担。失败时不会自动切换。</p>
          <p>加密凭据仅限本标签页，最长 8 小时。关闭标签页或服务重启后需重新连接。后台任务不使用此 Key。</p>
        </div>}
        {!personal && value && <p>切回知间模型将解除此标签页的个人连接。</p>}
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <button type="button" className="model-save" disabled={working || busy} onClick={() => void save()}>
        {working ? "正在处理…" : personal ? "测试连接并使用" : value ? "解除连接并切回知间" : "使用知间模型"}
      </button>
    </dialog>
  </>;
}
