import { useLayoutEffect, useRef, type KeyboardEvent } from "react";
import { MangoPeek } from "../../../components/brand/dogcat";
import { Icon } from "../../../components/ui/icons";

/**
 * 吸底输入条：单行起、自动增高（上限 132px）；发送后自动收回高度。
 * 桌面端回车发送（中文输入法组词中的回车不触发）、Shift+回车换行；
 * 生成中发送键变为停止键；历史读取中禁用，避免意外新建会话。
 */
export function ChatComposer({
  value,
  onChange,
  onSend,
  onStop,
  busy,
  disabled = false,
}: {
  value: string;
  onChange: (next: string) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  busy: boolean;
  disabled?: boolean;
}) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = value ? `${Math.min(el.scrollHeight, 132)}px` : "";
  }, [value]);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (disabled || busy) return;
    if (
      e.key === "Enter" &&
      !e.shiftKey &&
      !e.nativeEvent.isComposing &&
      window.matchMedia("(hover: hover)").matches
    ) {
      e.preventDefault();
      onSend(value);
    }
  };

  return (
    <form
      className="chat-composer"
      onSubmit={(e) => {
        e.preventDefault();
        if (!disabled) onSend(value);
      }}
    >
      <MangoPeek
        className={`composer-mango-peek${busy ? " is-thinking" : ""}`}
      />
      <textarea
        ref={textareaRef}
        rows={1}
        aria-label="给私人助手的话"
        placeholder={disabled ? "正在恢复私人会话……" : "想和 Mango 聊聊……"}
        enterKeyHint="send"
        required
        maxLength={2000}
        disabled={disabled}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={handleKeyDown}
      />
      {busy ? (
        <button
          type="button"
          className="chat-send is-stop"
          aria-label="停止生成"
          onClick={onStop}
        >
          <Icon name="stop" size={16} weight="fill" />
        </button>
      ) : (
        <button
          type="submit"
          className="chat-send"
          aria-label="发送"
          disabled={disabled || !value.trim()}
        >
          <Icon name="send" size={20} weight="fill" />
        </button>
      )}
    </form>
  );
}
