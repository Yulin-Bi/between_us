import { useEffect, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { spacePeer } from "../spaces/relationship-cover";

type ReaderRecord = {
  eyebrow: string;
  title: string;
  content: string;
  footnote?: string;
};

/** 演示用的共同建议与双方想法记录：支持左右滑动回看，过长记录点击弹窗看全文。 */
const proposals: Record<
  string,
  {
    startedAt: string;
    title: string;
    suggestion: string;
    brief: string;
    peerBrief: string;
    peerShared: boolean;
  }
> = {
  "demo-topic-move": {
    startedAt: "11月10日",
    title: "先各自想清楚，再用三个月做准备",
    suggestion:
      "这个月各自把顾虑写下来；下个月一起去看一次城市和住处；三个月内做决定，期间谁都可以随时喊停。搬家不是非黑即白的选择，先把「不确定」说出来，再决定要不要一起承担；期间保留退出的余地，反而更容易说出真实想法，也能让两个人在节奏一致的情况下再迈出下一步。",
    brief:
      "我最近在认真考虑换一份工作。如果去杭州，我希望我们能一起过去，但我不想让你因为我的选择而勉强自己。其实我也很担心新环境的适应成本、租房通勤以及离家更远之后的压力，所以很想先听听你最在意的部分是什么，我们可以慢慢找一个彼此都舒服的节奏。",
    peerBrief:
      "我很支持你去尝试更有空间的工作机会，也不排斥换一座城市重新开始。唯一顾虑的是我现在这份工作年底前还有两个项目要收尾，另外对那边的生活圈还不熟。如果我们能先去短住几天感受一下、把时间线放宽到明年春天，我会安心很多。",
    peerShared: true,
  },
};

const fallback = {
  startedAt: "11月11日",
  title: "先定一个双方都方便的时间",
  suggestion:
    "各自说一个方便的时间段，取交集；如果没有交集，再各让一步。先确认时间，再讨论细节，通常比一上来就谈方案更容易推进。",
  brief: "我这边工作日的晚上都可以，周末需要提前约，希望能留出半天自己休息。",
  peerBrief: "我周五晚上或者周日下午最宽裕，如果提前一周定下来基本都能配合。",
  peerShared: true,
};

const STEP_LABELS = ["邀请", "想法", "建议", "决定"] as const;

export function NegotiationDetail({ topicId }: { topicId: string }) {
  const { data } = useApp();
  const topic = data.topics.find((t) => t.id === topicId);
  const proposal = proposals[topicId] ?? fallback;
  const [status, setStatus] = useState<
    "pending" | "mine" | "revise" | "agreed"
  >("pending");
  const [shareBrief, setShareBrief] = useState(true);
  const [reader, setReader] = useState<ReaderRecord | null>(null);
  const [activeStep, setActiveStep] = useState(3);
  const [dragX, setDragX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (reader) {
        if (e.key === "Escape") setReader(null);
        return;
      }
      if (e.key === "ArrowLeft") setActiveStep((s) => Math.max(0, s - 1));
      else if (e.key === "ArrowRight")
        setActiveStep((s) => Math.min(STEP_LABELS.length - 1, s + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [reader]);

  if (!topic)
    return (
      <div className="negotiation-page">
        <p role="alert">议题不存在或没有访问权限。</p>
      </div>
    );

  const peerName = spacePeer(topic.relationship_id)?.name ?? "对方";

  const rubberband = (offset: number, dim: number, factor = 0.26) =>
    (offset * dim * factor) / (dim + factor * Math.abs(offset));

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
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
      setActiveStep((p) => p + 1);
    } else if (projected > width * 0.22 && activeStep > 0) {
      setActiveStep((p) => p - 1);
    }
  };

  const statusText =
    status === "agreed"
      ? "双方已确认"
      : status === "mine"
        ? "等待对方确认"
        : status === "revise"
          ? "已申请调整"
          : "有一份建议等你决定";

  const slides = [
    {
      key: "invite",
      title: "发起与邀请",
      badge: "双方已加入",
      body: (
        <>
          <p className="d1-step-lead">
            你于 {proposal.startedAt} 发起了这场商量，{peerName}已自愿接受邀请参与。
          </p>
          <div className="d1-step-meta-list">
            <div className="d1-step-meta-item">
              <span>发起方</span>
              <strong>我</strong>
            </div>
            <div className="d1-step-meta-item">
              <span>参与状态</span>
              <strong>双方均已加入</strong>
            </div>
            <div className="d1-step-meta-item">
              <span>想法原文</span>
              <strong>{shareBrief ? `允许${peerName}查看` : "仅自己可见"}</strong>
            </div>
          </div>
        </>
      ),
    },
    {
      key: "brief",
      title: "双方的想法记录",
      badge: "点击看完整原文",
      body: (
        <div className="d1-brief-stack">
          <div className="d1-brief-block">
            <button
              type="button"
              className="d1-brief-card"
              onClick={() =>
                setReader({
                  eyebrow: "第 2 步 · 整理想法",
                  title: "我的想法原文",
                  content: proposal.brief,
                  footnote: shareBrief
                    ? `已开启公开，${peerName}可查看这段原文`
                    : "当前仅自己可见",
                })
              }
            >
              <div className="d1-brief-card-head">
                <span className="d1-brief-who">我的想法</span>
                <span className="d1-brief-more">
                  全文 <Icon name="next" size={13} />
                </span>
              </div>
              <p className="d1-brief-excerpt">{proposal.brief}</p>
            </button>
            <div className="d1-brief-share-bar">
              <span>允许{peerName}查看原文</span>
              <button
                type="button"
                role="switch"
                aria-checked={shareBrief}
                aria-label={`允许${peerName}查看原文`}
                className={`d1-ios-switch is-sm${shareBrief ? " is-on" : ""}`}
                onClick={() => setShareBrief((v) => !v)}
              >
                <span className="d1-ios-switch-thumb" aria-hidden="true" />
              </button>
            </div>
          </div>

          {proposal.peerShared ? (
            <button
              type="button"
              className="d1-brief-card is-peer"
              onClick={() =>
                setReader({
                  eyebrow: "第 2 步 · 整理想法",
                  title: `${peerName}的想法原文`,
                  content: proposal.peerBrief,
                  footnote: `${peerName}已允许你在本次商量中查看原文`,
                })
              }
            >
              <div className="d1-brief-card-head">
                <span className="d1-brief-who">{peerName}的想法</span>
                <span className="d1-brief-more">
                  全文 <Icon name="next" size={13} />
                </span>
              </div>
              <p className="d1-brief-excerpt">{proposal.peerBrief}</p>
            </button>
          ) : (
            <div className="d1-brief-private-note">
              <span>{peerName}已完成整理 · 原文设为仅自己可见</span>
            </div>
          )}
        </div>
      ),
    },
    {
      key: "proposal",
      title: proposal.title,
      badge: "共同建议 · 第 1 版",
      body: (
        <button
          type="button"
          className="d1-step-proposal-trigger"
          onClick={() =>
            setReader({
              eyebrow: "第 3 步 · 共同建议（第 1 版）",
              title: proposal.title,
              content: proposal.suggestion,
            })
          }
        >
          <p className="d1-step-proposal-body is-clamped">
            {proposal.suggestion}
          </p>
          <span className="d1-step-read-more">
            查看完整建议 <Icon name="next" size={13} />
          </span>
        </button>
      ),
    },
    {
      key: "decide",
      title: status === "agreed" ? "已达成共同约定" : "双方确认这一版",
      badge:
        status === "agreed"
          ? "2 / 2 已确认"
          : status === "mine"
            ? "1 / 2 已同意"
            : "0 / 2 待确认",
      body: (
        <>
          <div className="d1-step-summary-box">
            <small>共同建议 · 第 1 版</small>
            <strong>{proposal.title}</strong>
          </div>
          <div className="d1-step-votes">
            <span
              className={
                status === "mine" || status === "agreed" ? "is-done" : ""
              }
            >
              <i>{status === "mine" || status === "agreed" ? "✓" : "·"}</i>
              我：
              {status === "mine" || status === "agreed"
                ? "已同意"
                : status === "revise"
                  ? "希望调整"
                  : "待决定"}
            </span>
            <span className={status === "agreed" ? "is-done" : ""}>
              <i>{status === "agreed" ? "✓" : "·"}</i>
              {peerName}：{status === "agreed" ? "已同意" : "等待中"}
            </span>
          </div>
          <div className="d1-step-actions">
            {status === "agreed" ? (
              <Link
                className="d1-step-link-btn"
                to={"/spaces/" + topic.relationship_id + "/tasks"}
              >
                <span>查看我们的约定</span>
                <Icon name="next" size={16} />
              </Link>
            ) : status === "mine" ? (
              <div className="d1-step-waiting">
                <p>你已同意这一版，等待{peerName}独立确认。</p>
                <Button
                  variant="outline"
                  className="d1-step-sub-btn"
                  onClick={() => setStatus("agreed")}
                >
                  模拟对方确认
                </Button>
              </div>
            ) : status === "revise" ? (
              <div className="d1-step-waiting">
                <p>已记下你想调整的想法，左滑可回看原建议。</p>
                <Button
                  variant="outline"
                  className="d1-step-sub-btn"
                  onClick={() => setStatus("pending")}
                >
                  重新选择
                </Button>
              </div>
            ) : (
              <div className="d1-step-btn-row">
                <Button
                  className="d1-step-primary-btn"
                  onClick={() => setStatus("mine")}
                >
                  愿意
                </Button>
                <Button
                  variant="outline"
                  className="d1-step-outline-btn"
                  onClick={() => setStatus("revise")}
                >
                  想调整
                </Button>
              </div>
            )}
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
          to={"/spaces/" + topic.relationship_id + "/negotiations"}
        >
          <Icon name="back" size={17} /> 全部商量
        </Link>
        <span
          className={`d1-neg-status-pill${status === "agreed" ? " is-agreed" : ""}`}
        >
          {statusText}
        </span>
      </div>

      <h1 className="d1-neg-title">{topic.topic}</h1>

      <nav className="d1-step-pills" aria-label="协商步骤">
        {STEP_LABELS.map((label, idx) => {
          const isDone = idx < 3 || status === "agreed";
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
                <p className="d1-reader-body">{reader.content}</p>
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
