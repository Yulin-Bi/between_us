export type LoadingVariant =
  | "cards"
  | "feed"
  | "list"
  | "detail"
  | "chat"
  | "page"
  | "spinner";

/** 轻量旋转加载环：用于按钮提交态与不适合骨架屏的极简过渡场景。 */
export function InlineSpinner({
  size = "md",
  className = "",
}: {
  size?: "sm" | "md";
  className?: string;
}) {
  return (
    <span
      className={`btn-spinner${size === "sm" ? " is-sm" : ""}${className ? " " + className : ""}`}
      aria-hidden="true"
    />
  );
}

/** 统一加载占位：默认按页面结构展示柔和骨架屏；极简/生成中场景传 variant="spinner" 或 compact。 */
export function Loading({
  label,
  compact = false,
  variant,
  count,
}: {
  label?: string;
  compact?: boolean;
  variant?: LoadingVariant;
  count?: number;
}) {
  const mode: LoadingVariant = variant ?? (compact ? "spinner" : "cards");
  const ariaLabel = label ?? "正在加载";

  if (mode === "spinner") {
    return (
      <div
        className={"loading-indicator" + (compact ? " compact" : "")}
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        <span
          className={"loading-ring" + (compact ? " is-compact" : "")}
          aria-hidden="true"
        />
      </div>
    );
  }

  if (mode === "chat") {
    return (
      <div
        className="sk-wrap sk-chat"
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        <div className="sk-bubble is-left" aria-hidden="true">
          <span className="sk-bar" style={{ width: "86%" }} />
          <span className="sk-bar" style={{ width: "62%" }} />
        </div>
        <div className="sk-bubble is-right" aria-hidden="true">
          <span className="sk-bar" style={{ width: "78%" }} />
        </div>
        <div className="sk-bubble is-left is-tall" aria-hidden="true">
          <span className="sk-bar" style={{ width: "92%" }} />
          <span className="sk-bar" style={{ width: "74%" }} />
          <span className="sk-bar" style={{ width: "48%" }} />
        </div>
      </div>
    );
  }

  if (mode === "detail") {
    return (
      <div
        className="sk-wrap sk-detail"
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        <div className="sk-card sk-detail-card" aria-hidden="true">
          <div className="sk-head">
            <span className="sk-bar is-pill" style={{ width: "76px" }} />
            <span className="sk-bar is-sm" style={{ width: "54px" }} />
          </div>
          <div className="sk-lines">
            <span className="sk-bar is-title" style={{ width: "62%" }} />
            <span className="sk-bar" style={{ width: "100%" }} />
            <span className="sk-bar" style={{ width: "94%" }} />
            <span className="sk-bar" style={{ width: "78%" }} />
          </div>
          <div className="sk-foot">
            <span className="sk-bar is-sm" style={{ width: "92px" }} />
            <span className="sk-bar is-sm" style={{ width: "60px" }} />
          </div>
        </div>
        <div className="sk-card sk-detail-sub" aria-hidden="true">
          <span className="sk-bar is-sm" style={{ width: "42%" }} />
          <span className="sk-bar" style={{ width: "84%" }} />
        </div>
      </div>
    );
  }

  if (mode === "list") {
    const rows = count ?? 3;
    return (
      <div
        className="sk-wrap sk-list"
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        {Array.from({ length: rows }, (_, i) => (
          <div className="sk-row" key={i} aria-hidden="true">
            <span className="sk-dot" />
            <div className="sk-row-copy">
              <span
                className="sk-bar"
                style={{ width: i % 2 === 0 ? "76%" : "64%" }}
              />
              <span
                className="sk-bar is-sm"
                style={{ width: i % 2 === 0 ? "44%" : "52%" }}
              />
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (mode === "feed") {
    const items = count ?? 2;
    return (
      <div
        className="sk-wrap sk-cards"
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        {Array.from({ length: items }, (_, i) => (
          <div className="sk-card" key={i} aria-hidden="true">
            <div className="sk-feed-head">
              <span className="sk-avatar" />
              <div className="sk-feed-meta">
                <span
                  className="sk-bar is-sm"
                  style={{ width: i % 2 === 0 ? "88px" : "104px" }}
                />
                <span className="sk-bar is-xs" style={{ width: "58px" }} />
              </div>
            </div>
            <div className="sk-lines">
              <span className="sk-bar" style={{ width: "96%" }} />
              <span
                className="sk-bar"
                style={{ width: i % 2 === 0 ? "78%" : "66%" }}
              />
            </div>
            <div className="sk-foot">
              <span className="sk-bar is-pill" style={{ width: "56px" }} />
              <span className="sk-bar is-pill" style={{ width: "56px" }} />
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (mode === "page") {
    return (
      <div
        className="sk-wrap sk-page"
        role="status"
        aria-label={ariaLabel}
      >
        <span className="sr-only">{ariaLabel}</span>
        <div className="sk-page-head" aria-hidden="true">
          <span className="sk-bar is-sm" style={{ width: "72px" }} />
          <span className="sk-bar is-hero" style={{ width: "44%" }} />
        </div>
        <div className="sk-cards" aria-hidden="true">
          {[0, 1].map((i) => (
            <div className="sk-card" key={i}>
              <div className="sk-head">
                <span className="sk-bar is-pill" style={{ width: "68px" }} />
                <span className="sk-bar is-xs" style={{ width: "52px" }} />
              </div>
              <div className="sk-lines">
                <span className="sk-bar" style={{ width: i === 0 ? "94%" : "86%" }} />
                <span className="sk-bar" style={{ width: i === 0 ? "72%" : "60%" }} />
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  const cards = count ?? 2;
  return (
    <div
      className="sk-wrap sk-cards"
      role="status"
      aria-label={ariaLabel}
    >
      <span className="sr-only">{ariaLabel}</span>
      {Array.from({ length: cards }, (_, i) => (
        <div className="sk-card" key={i} aria-hidden="true">
          <div className="sk-head">
            <span
              className="sk-bar is-pill"
              style={{ width: i % 2 === 0 ? "68px" : "84px" }}
            />
            <span className="sk-bar is-xs" style={{ width: "52px" }} />
          </div>
          <div className="sk-lines">
            <span className="sk-bar" style={{ width: i % 2 === 0 ? "95%" : "88%" }} />
            <span className="sk-bar" style={{ width: i % 2 === 0 ? "72%" : "64%" }} />
          </div>
        </div>
      ))}
    </div>
  );
}
