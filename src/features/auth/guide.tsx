import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon, type IconName } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";
import { PageHeader } from "../../components/page-primitives";

type Stage = {
  icon: IconName;
  title: string;
  body: string;
  hint: string;
  points: [string, string];
};

const stages: Stage[] = [
  {
    icon: "notes",
    title: "先把日常记下来",
    body: "待办、随记先留在你自己的个人备忘里。没有你的允许，它们不会进入任何关系空间。",
    hint: "个人域 · 默认不外发",
    points: ["待办、随记分开记录", "默认不交给 Mango 分析"],
  },
  {
    icon: "waves",
    title: "也留意情绪从哪来",
    body: "情绪海按天记录当下的感受。到了周末，可以把它整理成一封给自己的信，回看这一周发生了什么。",
    hint: "情绪海 · 周期回顾",
    points: ["按天记录当下的心情", "周末自动整理成回顾"],
  },
  {
    icon: "cards",
    title: "再把话带到关系里",
    body: "一句心里话、一张邀请、一次一起决定。说出口的和需要回应的分开处理，不容易被误解。",
    hint: "共同空间 · 心愿与协商",
    points: ["心里话与邀请分开处理", "一起决定时各写各的想法"],
  },
  {
    icon: "agent",
    title: "慢慢长出两份记忆",
    body: "个人画像记录你的偏好和状态，共同记忆记录你们的相处模式。前者你确认后才生效，后者要双方都确认。",
    hint: "双域记忆 · 可追溯、可撤回",
    points: ["个人画像逐条等你确认", "共同记忆要双方确认"],
  },
  {
    icon: "chat",
    title: "私人助手听得懂你们",
    body: "它会结合双方的性格、共同回忆和当下情境来回答；但只使用你授权过的内容，不会读取对方的私人原文。",
    hint: "空间私人助手 · 按授权取用",
    points: ["结合双方性格与共同回忆", "只读取授权过的内容"],
  },
  {
    icon: "scales",
    title: "建议也是会长的",
    body: "画像和记忆随记录不断更新，关系建议因此越来越贴近你们：从「先陪着你」，到「这件事可以这样开口」。",
    hint: "关系建议 · 越用越准",
    points: ["随记录持续更新", "给可执行的小步骤"],
  },
];

/**
 * 首次使用引导：一次只讲一件事，可以左右滑动或点按圆点切换。
 * 真正的登录与注册在 /login、/register；这里只解释产品怎么分工。
 */
export function Guide() {
  const trackRef = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(0);
  const last = stages.length - 1;

  const go = (next: number) => {
    const track = trackRef.current;
    const target = Math.min(Math.max(next, 0), last);
    setIndex(target);
    if (!track) return;
    const slide = track.children[target] as HTMLElement | undefined;
    if (!slide) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    track.scrollTo({
      left: slide.offsetLeft - track.offsetLeft,
      behavior: reduce ? "auto" : "smooth",
    });
  };

  const onScroll = () => {
    const track = trackRef.current;
    if (!track) return;
    const width = track.clientWidth || 1;
    const next = Math.round(track.scrollLeft / width);
    if (next !== index && next >= 0 && next <= last) setIndex(next);
  };

  return (
    <div className="guide-page">
      <div className="prototype-top">
        <Link className="back" to="/settings">
          <Icon name="back" size={16} /> 我的
        </Link>
        <span className="guide-top-actions">
          <span className="pill">首次使用引导</span>
          <span className="guide-count">
            {index + 1} / {stages.length}
          </span>
        </span>
      </div>

      <PageHeader
        kicker="GETTING STARTED"
        title={
          <>
            先认识一下
            <br />
            知间怎么陪你。
          </>
        }
        intro="六件小事，讲清我们各自负责什么、你的内容会去哪里。"
      />

      <section
        className="guide-stages"
        aria-roledescription="carousel"
        aria-label="入门介绍"
        onKeyDown={(e) => {
          if (e.key === "ArrowRight") go(index + 1);
          else if (e.key === "ArrowLeft") go(index - 1);
        }}
      >
        <div className="guide-track" ref={trackRef} onScroll={onScroll}>
          {stages.map((stage, step) => (
            <article
              className="guide-stage"
              key={stage.title}
              aria-roledescription="slide"
              aria-label={`${step + 1} / ${stages.length} ${stage.title}`}
            >
              <div className="guide-stage-head">
                <span className="guide-step">
                  {String(step + 1).padStart(2, "0")}
                </span>
                <span className="guide-badge">
                  <Icon name={stage.icon} size={20} />
                </span>
                <span className="guide-hint">{stage.hint}</span>
              </div>
              <h2>{stage.title}</h2>
              <p>{stage.body}</p>
              <ul className="guide-points">
                {stage.points.map((point) => (
                  <li key={point}>
                    <Icon name="check" size={16} />
                    {point}
                  </li>
                ))}
              </ul>
            </article>
          ))}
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
              onClick={() => go(step)}
            />
          ))}
        </div>

        <div className="guide-controls">
          <Button
            type="button"
            variant="outline"
            disabled={index === 0}
            onClick={() => go(index - 1)}
          >
            <Icon name="back" size={16} />
            上一页
          </Button>
          {index < last ? (
            <Button type="button" onClick={() => go(index + 1)}>
              下一页
              <Icon name="next" size={16} />
            </Button>
          ) : (
            <Button asChild>
              <Link to="/spaces">
                开始使用
                <Icon name="next" size={16} />
              </Link>
            </Button>
          )}
        </div>
      </section>
    </div>
  );
}
