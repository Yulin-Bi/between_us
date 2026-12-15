import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { agentServerUrl, requireClient } from "../../../lib/api";
import { ownerSession } from "../../../lib/session-boundary";
import { useApp } from "../../../app/provider";
import { Icon } from "../../../components/ui/icons";
import "./model-settings.css";

export type Selection = { ticket: string; expiresAt: number };
const storageKey = (owner: string) => "assistant-model:" + owner;
const expired = { ticket: "", expiresAt: 0 };

const selectionListeners = new Set<() => void>();
function notifySelectionChange() {
  selectionListeners.forEach((listener) => listener());
}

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

export function useModelSelection(owner: string | null) {
  const [state, setState] = useState(() => ({
    owner,
    value: readSelection(owner),
  }));

  useEffect(() => {
    const sync = () => setState({ owner, value: readSelection(owner) });
    sync();
    selectionListeners.add(sync);
    return () => {
      selectionListeners.delete(sync);
    };
  }, [owner]);

  const value = state.owner === owner ? state.value : readSelection(owner);

  const setSelection = useCallback(
    (next: Selection | null) => {
      setState({ owner, value: next });
      notifySelectionChange();
    },
    [owner],
  );

  return [value, setSelection] as const;
}

function formatExpiryTime(ts: number): string {
  if (!Number.isFinite(ts) || ts <= 0) return "";
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date(ts));
  } catch {
    return "";
  }
}

function useExpiryClock(expiresAt?: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setNow(Date.now());
    if (!expiresAt) return;
    const remaining = expiresAt - Date.now();
    if (remaining <= 0) return;
    const timer = window.setTimeout(
      () => setNow(Date.now()),
      Math.min(remaining + 500, 2_147_483_647),
    );
    return () => window.clearTimeout(timer);
  }, [expiresAt]);
  return [now, setNow] as const;
}

export function ModelSettingsSheet({
  open,
  owner,
  busy = false,
  value,
  onSelect,
  onClose,
}: {
  open: boolean;
  owner: string;
  busy?: boolean;
  value: Selection | null;
  onSelect: (next: Selection | null) => void;
  onClose: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const backdropDownRef = useRef(false);
  const controller = useRef<AbortController | null>(null);

  const [personal, setPersonal] = useState(false);
  const [hasDraft, setHasDraft] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useExpiryClock(value?.expiresAt);

  useEffect(() => () => controller.current?.abort(), []);

  useEffect(() => {
    if (!open) return;
    setNow(Date.now());
    setPersonal(!!value);
    setHasDraft(false);
    setShowKey(false);
    setError("");
    backdropDownRef.current = false;
  }, [open, value, setNow]);

  const closeModal = useCallback(() => {
    if (working) return;
    if (input.current) input.current.value = "";
    setHasDraft(false);
    setShowKey(false);
    setError("");
    onClose();
  }, [working, onClose]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !working) closeModal();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, working, closeModal]);

  const isExpired = !!value && (!value.ticket || now >= value.expiresAt);
  const isConnectedValid = !!value && !isExpired;
  const expiryText = isConnectedValid ? formatExpiryTime(value.expiresAt) : "";

  async function save() {
    if (working || busy) return;
    if (!personal && !value) {
      closeModal();
      return;
    }
    if (personal && isConnectedValid && !hasDraft) {
      closeModal();
      return;
    }
    setError("");
    setWorking(true);
    const action = new AbortController();
    controller.current = action;
    const timeout = setTimeout(() => action.abort(), 14000);
    try {
      const api = agentServerUrl("/v1/personal-agent/key");
      if (!api || new URL(api).protocol !== "https:")
        throw Error("请使用安全连接设置个人 Key");
      const { current, token } = await ownerSession(requireClient(), owner);
      const post = (url: string, body: string, type: string) =>
        fetch(url, {
          method: "POST",
          redirect: "error",
          cache: "no-store",
          signal: action.signal,
          headers: { Authorization: "Bearer " + token, "Content-Type": type },
          body,
        });
      let next: Selection | null = null;
      if (personal) {
        const raw = input.current?.value.trim() ?? "";
        if (!/^sk-[A-Za-z0-9_-]{16,192}$/.test(raw))
          throw Error("请填写完整的 DeepSeek API Key（sk- 开头）");
        const res = await post(api, raw, "text/plain");
        const data = await res.json().catch(() => null);
        if (
          !res.ok ||
          typeof data?.ticket !== "string" ||
          typeof data.expiresAt !== "number"
        ) {
          if (data?.detail === "KEY_INVALID")
            throw Error("Key 无效或没有权限，请检查后重新输入");
          if (data?.detail === "MODEL_UNAVAILABLE")
            throw Error("这个 Key 目前无法使用 DeepSeek Flash");
          if (data?.detail === "KEY_CHECK_BUSY")
            throw Error("验证请求较频繁，请稍后再试");
          if (data?.detail === "KEY_CHECK_UNAVAILABLE")
            throw Error("DeepSeek 校验接口暂时无响应，请稍后再试");
          throw Error("连接测试失败，请检查登录状态或稍后再试");
        }
        next = { ticket: data.ticket, expiresAt: data.expiresAt };
      }
      if (!current() || action.signal.aborted) return;
      if (value?.ticket) {
        const removed = await post(
          api + "/remove",
          JSON.stringify({ ticket: value.ticket }),
          "application/json",
        );
        if (!removed.ok) throw Error("原连接尚未解除，请稍后重试");
      }
      if (!current() || action.signal.aborted) return;
      try {
        if (next) sessionStorage.setItem(storageKey(owner), JSON.stringify(next));
        else sessionStorage.removeItem(storageKey(owner));
      } catch {
        throw Error("请允许此页面使用会话存储后再试");
      }
      setNow(Date.now());
      onSelect(next);
      setHasDraft(false);
      setShowKey(false);
      onClose();
    } catch (e) {
      setError(
        e instanceof Error && e.name === "Error"
          ? e.message
          : "连接未完成，请稍后重试",
      );
    } finally {
      clearTimeout(timeout);
      if (input.current) input.current.value = "";
      setHasDraft(false);
      setShowKey(false);
      setWorking(false);
    }
  }

  const saveLabel = working
    ? "正在处理…"
    : personal
      ? isConnectedValid
        ? hasDraft
          ? "测试连接并更换 Key"
          : "继续使用当前 Key"
        : "测试连接并使用"
      : value
        ? "解除连接并切回知间"
        : "使用知间模型";

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div
      className="calendar-modal-backdrop d1-model-backdrop"
      role="presentation"
      onPointerDown={(e) => {
        backdropDownRef.current = e.target === e.currentTarget;
      }}
      onClick={(e) => {
        if (
          e.target === e.currentTarget &&
          backdropDownRef.current &&
          !working
        ) {
          backdropDownRef.current = false;
          closeModal();
        }
      }}
    >
      <div
        className="assistant-model-dialog d1-model-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-title"
        aria-busy={working}
      >
        <div className="d1-model-grabber" aria-hidden="true" />

        <header className="d1-model-head">
          <div className="d1-model-head-copy">
            <h2 id="model-title">私人助手模型</h2>
            <p>仅影响你在私人助手里新发送的消息</p>
          </div>
          <button
            type="button"
            className="d1-model-close"
            disabled={working}
            aria-label="关闭模型设置"
            onClick={closeModal}
          >
            <svg
              viewBox="0 0 24 24"
              width="15"
              height="15"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.1"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div className="d1-model-scroll">
          <fieldset className="d1-model-fieldset" disabled={working}>
            <legend className="d1-model-legend">选择模型来源</legend>

            <div className="d1-model-options">
              <label
                className={`model-source d1-model-option${!personal ? " is-selected" : ""}`}
              >
                <input
                  type="radio"
                  name="model-source"
                  className="d1-model-radio"
                  checked={!personal}
                  onChange={() => {
                    setPersonal(false);
                    setError("");
                  }}
                />
                <span className="d1-model-option-ico" aria-hidden="true">
                  <svg
                    viewBox="0 0 24 24"
                    width="17"
                    height="17"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
                    <path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z" />
                  </svg>
                </span>
                <span className="d1-model-option-body">
                  <span className="d1-model-option-title-row">
                    <b>使用知间模型</b>
                    <em className="d1-model-badge">默认</em>
                  </span>
                  <small>不设每日次数上限，高峰期自动排队。</small>
                </span>
                <span className="d1-model-check" aria-hidden="true" />
              </label>

              <label
                className={`model-source d1-model-option${personal ? " is-selected" : ""}`}
              >
                <input
                  type="radio"
                  name="model-source"
                  className="d1-model-radio"
                  checked={personal}
                  onChange={() => {
                    setPersonal(true);
                    setError("");
                  }}
                />
                <span className="d1-model-option-ico" aria-hidden="true">
                  <svg
                    viewBox="0 0 24 24"
                    width="17"
                    height="17"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <circle cx="8" cy="15" r="4" />
                    <path d="M10.85 12.15 19 4" />
                    <path d="M18 5l2 2" />
                    <path d="M15 8l2 2" />
                  </svg>
                </span>
                <span className="d1-model-option-body">
                  <span className="d1-model-option-title-row">
                    <b>使用个人 DeepSeek Key</b>
                    {value && (
                      <em
                        className={`d1-model-badge${isExpired ? " is-warn" : " is-active"}`}
                      >
                        {isExpired ? "已失效" : "已连接"}
                      </em>
                    )}
                  </span>
                  <small>使用个人额度，独立排队，共享服务处理能力。</small>
                </span>
                <span className="d1-model-check" aria-hidden="true" />
              </label>
            </div>

            {personal && (
              <div className="model-secret d1-model-secret">
                {value && (
                  <div
                    className={`d1-model-status-strip${isExpired ? " is-expired" : ""}`}
                  >
                    <span className="d1-model-status-dot" aria-hidden="true" />
                    <span>
                      {isExpired
                        ? "当前个人 Key 已过期或失效，请重新输入连接。"
                        : `已连接个人 Key${expiryText ? `（有效至 ${expiryText}）` : ""}，下方输入可更换。`}
                    </span>
                  </div>
                )}

                <div className="d1-model-field-head">
                  <label htmlFor="d1-personal-key-input">
                    DeepSeek Flash · API Key
                  </label>
                  <span>仅本页临时加密</span>
                </div>
                <div className="d1-model-input-wrap">
                  <input
                    id="d1-personal-key-input"
                    ref={input}
                    type={showKey ? "text" : "password"}
                    autoComplete="off"
                    autoCapitalize="off"
                    autoCorrect="off"
                    spellCheck={false}
                    maxLength={195}
                    placeholder={
                      isConnectedValid
                        ? "输入新的 sk-… 以更换（留空则保持当前）"
                        : "输入你的 sk-… API Key"
                    }
                    onChange={(e) => {
                      setHasDraft(e.target.value.trim().length > 0);
                      if (error) setError("");
                    }}
                  />
                  <button
                    type="button"
                    className="d1-model-eye"
                    aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                    title={showKey ? "隐藏" : "显示"}
                    onClick={() => setShowKey((prev) => !prev)}
                  >
                    {showKey ? (
                      <svg
                        viewBox="0 0 24 24"
                        width="16"
                        height="16"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-5 0-9.27-3.11-11-8a11.83 11.83 0 0 1 4.18-5.26" />
                        <path d="M9.9 4.24A10.94 10.94 0 0 1 12 4c5 0 9.27 3.11 11 8a11.77 11.77 0 0 1-2.16 3.19" />
                        <path d="M1 1l22 22" />
                      </svg>
                    ) : (
                      <svg
                        viewBox="0 0 24 24"
                        width="16"
                        height="16"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                        <circle cx="12" cy="12" r="3" />
                      </svg>
                    )}
                  </button>
                </div>

                <div className="d1-model-note">
                  <div className="d1-model-note-title">
                    <svg
                      viewBox="0 0 24 24"
                      width="14"
                      height="14"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.9"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                    </svg>
                    <span>隐私与使用说明</span>
                  </div>
                  <ul>
                    <li>
                      加密凭据仅存于本标签页（最长 8 小时），关闭页面或服务重启后自动失效，不写入数据库。
                    </li>
                    <li>
                      仅用于本轮对话与已授权记忆转发，费用由你的 DeepSeek 账号承担；后台任务不使用此 Key。
                    </li>
                    <li>
                      请使用本人获准的专用 Key；验证或调用失败时不会自动切回知间模型。
                    </li>
                  </ul>
                </div>
              </div>
            )}

            {!personal && value && (
              <div className="d1-model-disconnect-callout">
                切回知间模型后，将立即解除当前标签页的个人 Key 连接。
              </div>
            )}
          </fieldset>

          {error && (
            <p className="d1-model-error" role="alert">
              {error}
            </p>
          )}
        </div>

        <div className="d1-model-footer">
          <button
            type="button"
            className="model-save d1-model-save"
            disabled={working || busy}
            onClick={() => void save()}
          >
            {working && <span className="d1-model-spinner" aria-hidden="true" />}
            <span>{saveLabel}</span>
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** 「我的」页面分组列表入口行（Apple Inset Grouped 风格） */
export function ModelSettingsRow() {
  const { user } = useApp();
  const [selected, setSelected] = useModelSelection(user);
  const [open, setOpen] = useState(false);
  const [now] = useExpiryClock(selected?.expiresAt);

  if (!user) return null;

  const isExpired = !!selected && (!selected.ticket || now >= selected.expiresAt);
  const isConnectedValid = !!selected && !isExpired;
  const expiryText = isConnectedValid ? formatExpiryTime(selected.expiresAt) : "";

  const description = isExpired
    ? "个人 Key 已失效，点击重连"
    : isConnectedValid
      ? `个人 Key 有效至 ${expiryText || "本页结束"}`
      : "使用知间模型或个人 DeepSeek Key";

  return (
    <>
      <button
        type="button"
        className="prototype-feature d1-model-settings-row"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
      >
        <span className="feature-figure" aria-hidden="true">
          <svg
            viewBox="0 0 24 24"
            width="20"
            height="20"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <circle cx="8" cy="15" r="4" />
            <path d="M10.85 12.15 19 4" />
            <path d="M18 5l2 2" />
            <path d="M15 8l2 2" />
          </svg>
        </span>
        <span>
          <strong>私人助手模型</strong>
          <small>{description}</small>
        </span>
        {selected && (
          <span
            className={`d1-model-row-pill${isExpired ? " is-expired" : ""}`}
            aria-hidden="true"
          >
            <i />
            {isExpired ? "已失效" : "个人 Key"}
          </span>
        )}
        <Icon name="next" size={16} />
      </button>

      <ModelSettingsSheet
        open={open}
        owner={user}
        value={selected}
        onSelect={setSelected}
        onClose={() => setOpen(false)}
      />
    </>
  );
}

/** 聊天页轻量联动胶囊：平时完全隐藏，仅在已连接个人 Key 或失效时露面，支持一键重连/切回 */
export function ModelSettings({
  owner,
  busy,
  value,
  onSelect,
  open: controlledOpen,
  onOpenChange,
}: {
  owner: string;
  busy: boolean;
  value: Selection | null;
  onSelect: (next: Selection | null) => void;
  open?: boolean;
  onOpenChange?: (next: boolean) => void;
}) {
  const [innerOpen, setInnerOpen] = useState(false);
  const [now] = useExpiryClock(value?.expiresAt);
  const open = controlledOpen ?? innerOpen;
  const setOpen = (next: boolean) => {
    setInnerOpen(next);
    onOpenChange?.(next);
  };

  const isExpired = !!value && (!value.ticket || now >= value.expiresAt);

  return (
    <>
      {value && (
        <button
          type="button"
          aria-label="模型设置"
          aria-haspopup="dialog"
          aria-expanded={open}
          title="管理个人模型 Key"
          className={`assistant-model-button d1-model-trigger ${isExpired ? "is-expired" : "is-personal"}`}
          disabled={busy}
          onClick={() => setOpen(true)}
        >
          <span className="d1-model-trigger-dot" aria-hidden="true" />
          <span className="d1-model-trigger-text">
            {isExpired ? "Key 已失效" : "个人 Key"}
          </span>
          <svg
            className="d1-model-trigger-chevron"
            viewBox="0 0 16 16"
            width="12"
            height="12"
            aria-hidden="true"
          >
            <path
              d="m4.25 6.25 3.75 3.75 3.75-3.75"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      )}

      <ModelSettingsSheet
        open={open}
        owner={owner}
        busy={busy}
        value={value}
        onSelect={onSelect}
        onClose={() => setOpen(false)}
      />
    </>
  );
}
