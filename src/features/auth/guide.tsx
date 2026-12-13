import { useEffect, useRef, useState, type PointerEvent } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";

type Stage = {
  art: string;
  title: string;
  body: string;
  hint: string;
};

const stages: Stage[] = [
  {
    art: "/assets/dogcat/demo1-pastel/guide-01.webp",
    title: "先把日常记下来",
    body: "待办、随记先留在你自己的个人备忘里。没有你的允许，它们不会进入任何关系空间。",
    hint: "个人域 · 默认不外发",
  },
  {
    art: "/assets/dogcat/demo1-pastel/guide-02.webp",
    title: "也留意情绪从哪来",
    body: "情绪海按天记录当下的感受。到了周末，可以把它整理成一封给自己的信，回看这一周发生了什么。",
    hint: "情绪海 · 周期回顾",
  },
  {
    art: "/assets/dogcat/demo1-pastel/guide-03.webp",
    title: "再把话带到关系里",
    body: "一句心里话、一张邀请、一次一起决定。说出口的和需要回应的分开处理，不容易被误解。",
    hint: "共同空间 · 心愿与协商",
  },
  {
    art: "/assets/dogcat/demo1-pastel/guide-04.webp",
    title: "慢慢长出两份记忆",
    body: "个人画像记录你的偏好和状态，共同记忆记录你们的相处模式。前者你确认后才生效，后者要双方都确认。",
    hint: "双域记忆 · 可追溯、可撤回",
  },
  {
    art: "/assets/dogcat/demo1-pastel/guide-05.webp",
    title: "私人助手听得懂你们",
    body: "它会结合双方的性格、共同回忆和当下情境来回答；但只使用你授权过的内容，不会读取对方的私人原文。",
    hint: "空间私人助手 · 按授权取用",
  },
  {
    art: "/assets/dogcat/demo1-pastel/guide-06.webp",
    title: "建议也是会长的",
    body: "画像和记忆随记录不断更新，关系建议因此越来越贴近你们：从「先陪着你」，到「这件事可以这样开口」。",
    hint: "关系建议 · 越用越准",
  },
];

// 滑动窗口上限：恒定最多挂载 5 张卡片，避免渲染开销随卡片数增长
const GUIDE_RENDER_BEHIND = 1;
const GUIDE_RENDER_AHEAD = 3;

function rubberband(offset: number, dim: number, factor = 0.28) {
  return (offset * dim * factor) / (dim + factor * Math.abs(offset));
}

function getDepthPose(d: number) {
  const cd = Math.max(0, Math.min(d, 3));
  const y =
    cd <= 1 ? cd * 11 : cd <= 2 ? 11 + (cd - 1) * 9 : 20 + (cd - 2) * 5;
  const scale = 1 - Math.min(cd, 2.5) * 0.046;
  const opacity = cd <= 2 ? 1 : Math.max(0, 3 - cd);
  const veil = Math.min(cd, 2) * 0.5;
  return { y, scale, opacity, veil };
}

/**
 * 首次使用引导：真实物理堆叠卡片，左右跟手滑动切换。
 */
export function Guide() {
  const [index, setIndex] = useState(0);
  const [dragX, setDragX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [deckWidth, setDeckWidth] = useState(350);
  const deckRef = useRef<HTMLDivElement | null>(null);
  const dragStart = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);
  const didSwipe = useRef(false);

  const total = stages.length;
  const last = total - 1;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") setIndex((i) => Math.min(i + 1, last));
      else if (e.key === "ArrowLeft") setIndex((i) => Math.max(i - 1, 0));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [last]);

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
    const measured = deckRef.current?.clientWidth;
    if (measured && measured > 0) setDeckWidth(measured);
    dragStart.current = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      captured: false,
      lastX: e.clientX,
      lastT: performance.now(),
      vx: 0,
    };
    didSwipe.current = false;
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragStart.current;
    if (!s || s.id !== e.pointerId) return;
    const dx = e.clientX - s.x;
    const dy = e.clientY - s.y;
    if (!s.captured) {
      if (Math.abs(dx) <= 6 || Math.abs(dx) <= Math.abs(dy)) return;
      s.captured = true;
      didSwipe.current = true;
      setDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    const now = performance.now();
    const dt = Math.max(1, now - s.lastT);
    const instVx = (e.clientX - s.lastX) / dt;
    s.vx = s.vx * 0.45 + instVx * 0.55;
    s.lastX = e.clientX;
    s.lastT = now;
    setDragX(dx);
  };

  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragStart.current;
    if (!s || s.id !== e.pointerId) return;
    const dx = e.clientX - s.x;
    const projectedDx = dx + s.vx * 160;
    dragStart.current = null;
    setDragging(false);
    setDragX(0);
    if (didSwipe.current) {
      if ((dx <= -52 || projectedDx <= -125) && index < last) {
        setIndex(index + 1);
      } else if ((dx >= 52 || projectedDx >= 125) && index > 0) {
        setIndex(index - 1);
      }
    }
  };

  const getCardPresentation = (step: number) => {
    const rel = step - index;
    const W = deckWidth || 350;
    const offLeft = -(W + 46);
    const transition = dragging
      ? "none"
      : "transform 340ms cubic-bezier(0.22, 1, 0.36, 1), opacity 220ms ease";

    if (dragX < 0) {
      if (index >= last) {
        if (rel === 0) {
          const rb = rubberband(dragX, W, 0.28);
          return {
            style: {
              transform: `translate3d(${rb}px, 0, 0) rotate(${(rb / W) * 2.4}deg)`,
              opacity: 1,
              zIndex: 30,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        return {
          style: {
            transform: `translate3d(${offLeft}px, 12px, 0) rotate(-5.5deg)`,
            opacity: 1,
            zIndex: 40 + rel,
            pointerEvents: "none" as const,
            transition,
          },
          veilFactor: 0,
          isFront: false,
        };
      }

      const p = Math.min(1, Math.max(0, -dragX / (W * 0.78)));
      if (rel === 0) {
        const ty = Math.abs(dragX) * 0.032;
        const rot = (dragX / W) * 5.2;
        return {
          style: {
            transform: `translate3d(${dragX}px, ${ty}px, 0) rotate(${rot}deg)`,
            opacity: 1,
            zIndex: 30,
            transition,
          },
          veilFactor: 0,
          isFront: true,
        };
      }
      if (rel > 0) {
        const pose = getDepthPose(rel - p);
        return {
          style: {
            transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
            opacity: pose.opacity,
            zIndex: 30 - rel,
            pointerEvents: "none" as const,
            transition,
          },
          veilFactor: pose.veil,
          isFront: false,
        };
      }
      return {
        style: {
          transform: `translate3d(${offLeft}px, 12px, 0) rotate(-5.5deg)`,
          opacity: 1,
          zIndex: 40 + rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: 0,
        isFront: false,
      };
    }

    if (dragX > 0) {
      if (index <= 0) {
        if (rel === 0) {
          const rb = rubberband(dragX, W, 0.28);
          return {
            style: {
              transform: `translate3d(${rb}px, 0, 0) rotate(${(rb / W) * 2.4}deg)`,
              opacity: 1,
              zIndex: 30,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        if (rel > 0) {
          const pose = getDepthPose(rel);
          return {
            style: {
              transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
              opacity: pose.opacity,
              zIndex: 30 - rel,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: pose.veil,
            isFront: false,
          };
        }
      } else {
        const p = Math.min(1, Math.max(0, dragX / (W * 0.78)));
        if (rel === -1) {
          const rawTx = offLeft + dragX * 1.1;
          const tx = rawTx <= 0 ? rawTx : rubberband(rawTx, W, 0.25);
          const rot = Math.min(0, (tx / W) * 5.2);
          const ty = Math.max(0, (1 - p) * 10);
          return {
            style: {
              transform: `translate3d(${tx}px, ${ty}px, 0) rotate(${rot}deg)`,
              opacity: 1,
              zIndex: 40,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        if (rel >= 0) {
          const pose = getDepthPose(rel + p);
          return {
            style: {
              transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
              opacity: pose.opacity,
              zIndex: 30 - rel,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: pose.veil,
            isFront: false,
          };
        }
      }
      return {
        style: {
          transform: `translate3d(${offLeft}px, 12px, 0) rotate(-5.5deg)`,
          opacity: 1,
          zIndex: 40 + rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: 0,
        isFront: false,
      };
    }

    if (rel === 0) {
      return {
        style: {
          transform: "translate3d(0, 0, 0) scale(1)",
          opacity: 1,
          zIndex: 30,
          transition,
        },
        veilFactor: 0,
        isFront: true,
      };
    }
    if (rel > 0) {
      const pose = getDepthPose(rel);
      return {
        style: {
          transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
          opacity: pose.opacity,
          zIndex: 30 - rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: pose.veil,
        isFront: false,
      };
    }
    return {
      style: {
        transform: `translate3d(${offLeft}px, 12px, 0) rotate(-5.5deg)`,
        opacity: 1,
        zIndex: 40 + rel,
        pointerEvents: "none" as const,
        transition,
      },
      veilFactor: 0,
      isFront: false,
    };
  };

  const winStart = Math.max(0, index - GUIDE_RENDER_BEHIND);
  const winEnd = Math.min(last, index + GUIDE_RENDER_AHEAD);
  const visibleStages = stages
    .slice(winStart, winEnd + 1)
    .map((stage, offset) => ({ stage, step: winStart + offset }));

  return (
    <div className="guide-page">
      <div className="prototype-top">
        <Link className="back" to="/settings">
          <Icon name="back" size={17} /> 我的
        </Link>
        <span className="guide-top-actions">
          <span className="pill">首次使用引导</span>
          <span className="guide-count">
            {index + 1} / {total}
          </span>
        </span>
      </div>

      <h1 className="d1-editorial-title">
        先认识一下
        <br />
        知间怎么陪你。
      </h1>

      <section
        className="guide-stages d1-guide-stage-wrap"
        aria-roledescription="carousel"
        aria-label="入门介绍"
      >
        <div
          ref={deckRef}
          className="d1-guide-deck"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          {visibleStages.map(({ stage, step }) => {
            const { style, veilFactor, isFront } = getCardPresentation(step);
            const isActive = step === index;
            return (
              <article
                key={stage.title}
                className={`d1-guide-card${isFront ? " is-front" : ""}`}
                style={style}
                aria-roledescription="slide"
                aria-label={`${step + 1} / ${total} ${stage.title}`}
                aria-hidden={!isActive}
              >
                <div className="d1-guide-card-inner">
                  <div className="d1-guide-card-head">
                    <span className="d1-guide-step">
                      {String(step + 1).padStart(2, "0")}
                    </span>
                    <span className="d1-guide-hint">{stage.hint}</span>
                  </div>
                  <div className="d1-guide-visual">
                    <img src={stage.art} alt="" aria-hidden="true" />
                  </div>
                  <div className="d1-guide-copy">
                    <h2>{stage.title}</h2>
                    <p>{stage.body}</p>
                  </div>
                </div>
                <div
                  className="d1-stack-card-veil"
                  style={{ opacity: veilFactor }}
                  aria-hidden="true"
                />
              </article>
            );
          })}
        </div>

        <div className="guide-dots" role="tablist" aria-label="切换介绍">
          {stages.map((stage, step) => (
            <button
              key={stage.title}
              type="button"
              role="tab"
              aria-selected={step === index}
              aria-label={`第 ${step + 1} 页：${stage.title}`}
              className={step === index ? "is-active" : ""}
              onClick={() => setIndex(step)}
            />
          ))}
        </div>

        <div className="d1-guide-end-slot">
          {index === last && (
            <Button asChild className="d1-guide-start-btn">
              <Link to="/spaces">
                开始进入知间 <Icon name="next" size={15} />
              </Link>
            </Button>
          )}
        </div>
      </section>
    </div>
  );
}
