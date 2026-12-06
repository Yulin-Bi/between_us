import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Icon, type IconName, type IconSize } from "./ui/icons";
import { DogcatScene } from "./brand/dogcat";

export function FeatureRow({
  to,
  icon,
  title,
  description,
}: {
  to: string;
  icon: IconName;
  title: string;
  description: string;
}) {
  return (
    <Link className="prototype-feature" to={to}>
      <span className="feature-figure">
        <Icon name={icon} size={24} />
      </span>
      <span>
        <strong>{title}</strong>
        <small>{description}</small>
      </span>
      <Icon name="next" size={16} />
    </Link>
  );
}
/** 返回链接：统一图标尺寸与间距，供不套 `.prototype-top` 的页面直接使用。 */
export function BackLink({
  to,
  label,
  iconSize = 16,
}: {
  to: string;
  label: ReactNode;
  iconSize?: IconSize;
}) {
  return (
    <Link className="back" to={to}>
      <Icon name="back" size={iconSize} /> {label}
    </Link>
  );
}
/**
 * 页面头部统一入口：返回链接 / kicker / 标题 / 引导语 / 右侧动作。
 * 结构刻意与旧的逐页手写保持一致（不额外包一层），这样迁移不会改变布局。
 */
export function PageHeader({
  kicker,
  title,
  intro,
  back,
  backLabel = "返回",
  backIconSize = 16,
  action,
  actionPlacement = "top",
  className,
  introClassName = "page-intro",
  children,
}: {
  kicker?: string;
  title: ReactNode;
  intro?: ReactNode;
  back?: string;
  backLabel?: ReactNode;
  backIconSize?: IconSize;
  action?: ReactNode;
  /** top：动作与返回链接同排；heading：动作放在标题行右侧。 */
  actionPlacement?: "top" | "heading";
  className?: string;
  introClassName?: string;
  children?: ReactNode;
}) {
  const heading = <h1>{title}</h1>;
  const backLink = back ? (
    <Link className="back" to={back}>
      <Icon name="back" size={backIconSize} /> {backLabel}
    </Link>
  ) : null;
  const body = (
    <>
      {kicker && <small className="page-kicker">{kicker}</small>}
      {actionPlacement === "heading" ? (
        <header className="page-heading">
          {heading}
          {action}
        </header>
      ) : (
        heading
      )}
      {intro !== undefined && <p className={introClassName}>{intro}</p>}
      {children}
    </>
  );
  const topAction = actionPlacement === "top" ? action : undefined;
  return (
    <>
      {(back || topAction) && (
        <div className="prototype-top">
          {backLink}
          {topAction}
        </div>
      )}
      {className ? <header className={className}>{body}</header> : body}
    </>
  );
}
export function PageIntro({
  kicker,
  title,
  description,
  back,
  to,
  children,
}: {
  kicker?: string;
  title: string;
  description: string;
  back?: string;
  to?: string;
  children?: ReactNode;
}) {
  return (
    <PageHeader
      kicker={kicker}
      title={title}
      intro={description}
      back={to}
      backLabel={back ?? "返回"}
      action={children}
    />
  );
}
export function DecisionHero() {
  return (
    <div className="prototype-hero decision-hero">
      <div>
        <small>两个人的想法</small>
        <h2>
          找到一个
          <br />
          都舒服的答案。
        </h2>
        <p>Mango 提供建议，最后由你们决定。</p>
      </div>
      <DogcatScene name="decision" />
    </div>
  );
}
export function Unavailable({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="unavailable-feature">
      <span className="pill">暂未开放</span>
      <strong>{title}</strong>
      <p>{children}</p>
    </div>
  );
}
