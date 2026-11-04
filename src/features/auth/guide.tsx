import { Icon } from "../../components/ui/icons";
import { Link } from "react-router-dom";
import { DogcatScene } from "../../components/brand/dogcat";
import { BrandMark } from "../../components/brand/brand";
import { Button } from "../../components/ui/button";
import { PageHeader } from "../../components/page-primitives";

const steps = [
  {
    title: "个人备忘",
    body: "记事实、随记和待办，默认不交给 Mango 分析。",
  },
  {
    title: "每段关系都有自己的空间",
    body: "私人情绪海与共享卡片分开，不会互相混淆。",
  },
  {
    title: "可选择的 Mango 协作",
    body: "在「我的」中集中配置权限，日常不反复打扰。",
  },
];

/**
 * 首次使用引导。真正的登录与注册在 /login、/register，
 * 这个页面只解释产品怎么分工，不承担身份验证。
 */
export function Guide() {
  return (
    <div className="guide-page">
      <div className="prototype-top">
        <Link className="back" to="/settings">
          <Icon name="back" size={17} /> 我的
        </Link>
        <span className="pill">首次使用引导</span>
      </div>
      <div className="guide-hero">
        <span className="wordmark">
          <BrandMark />
          知间
        </span>
        <DogcatScene name="garden" />
      </div>
      <PageHeader
        kicker="TWO LIVES · ONE CONNECTION"
        title={
          <>
            有自己的生活，
            <br />
            也有一起的日常。
          </>
        }
        intro="把自己的备忘留在个人空间，把情绪和商量留在某一段关系里。"
      />
      {steps.map((step, index) => (
        <div className="step-row" key={step.title}>
          <span className={"step-index" + (index ? "" : " active")}>
            {index + 1}
          </span>
          <div>
            <strong>{step.title}</strong>
            <p>{step.body}</p>
          </div>
        </div>
      ))}
      <Button asChild>
        <Link to="/spaces">走进关系空间</Link>
      </Button>
      <p className="note-footer">
        私人记录只有你能看到；共享内容需要你确认后才会发给对方。
      </p>
    </div>
  );
}
