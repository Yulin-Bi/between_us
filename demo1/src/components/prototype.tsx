import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Icon, type IconName } from "./ui/icons";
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
export function PageIntro({
  title,
  description,
  back,
  to,
  children,
}: {
  title: string;
  description: string;
  back?: string;
  to?: string;
  children?: ReactNode;
}) {
  return (
    <>
      <div className="prototype-top">
        {to && (
          <Link className="back" to={to}>
            <Icon name="back" size={16} /> {back ?? "返回"}
          </Link>
        )}
        {children}
      </div>
      <h1>{title}</h1>
      {description && <p className="page-intro">{description}</p>}
    </>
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
