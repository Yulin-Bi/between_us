import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { PageIntro, FeatureRow } from "../../components/prototype";
import { useSpaces } from "./service";
import { Invite } from "./invite";
import { Leave } from "./leave";
import { themes, useRelationshipTheme, type Theme } from "./theme";
import { kinds } from "../../lib/domain";
import { demo } from "../../lib/client";
import { useSpaceSummary } from "./summary";
import { Loading } from "../../components/ui/loading";
export function SpaceSettings({ invite = false }: { invite?: boolean }) {
  const { id = "" } = useParams();
  const { spaces, loading, error } = useSpaces();
  const space = spaces.find((item) => item.id === id);
  const { theme, setTheme } = useRelationshipTheme(id, space?.type ?? "custom");
  const [failed, setFailed] = useState(false);
  const summary = useSpaceSummary(id);
  const needsInvite = demo ? !["garden","home"].includes(id) : summary.data?.members===1;
  if (loading) return <Loading label="正在读取空间" />;
  if (error || !space)
    return (
      <div role="alert">
        空间不存在或没有访问权限。
        <Link className="back" to="/spaces">
          返回关系空间
        </Link>
      </div>
    );
  return (
    <div className="space-settings">
      <PageIntro
        title={invite ? "邀请加入" : "空间设置"}
        description={
          invite
            ? "将邀请链接私下发给对方，让他们自行决定是否加入。"
            : "只调整这段关系的主题和成员设置，不影响其他空间。"
        }
        to={"/spaces/" + id}
        back={space.name}
      />
      {invite ? (
        <div className="invitation-card">
          <span className="pill">{kinds[space.type]}</span>
          <h2>邀请加入「{space.name}」</h2>
          <Invite id={id} />
        </div>
      ) : (
        <>
          <div className="section-heading">
            <h2>空间信息</h2>
          </div>
          <div className="card">
            <strong>{space.name}</strong>
            <p>{kinds[space.type]} · 私人内容各自保管</p>
          </div>
          <div className="section-heading">
            <h2>空间主题</h2>
          </div>
          <fieldset className="theme-options">
            <legend>空间配色 · 仅保存于当前账号的此设备</legend>
            {Object.entries(themes).map(([value, label]) => (
              <button
                type="button"
                key={value}
                aria-pressed={theme === value}
                className={"theme-swatch theme-" + value}
                onClick={() => setFailed(!setTheme(value as Theme))}
              >
                <i aria-hidden="true" />
                {label}
                {theme === value ? " ✓" : ""}
              </button>
            ))}
          </fieldset>
          {failed && <p role="alert">当前浏览器无法保存配色。</p>}
          <div className="section-heading">
            <h2>成员与隐私</h2>
          </div>
          {needsInvite && <FeatureRow
            to={"/spaces/" + id + "/invite"}
            icon="custom"
            title="邀请另一个人"
            description="生成邀请，加入需要对方同意"
          />}
          <FeatureRow
            to="/settings/ai"
            icon="lock"
            title="狗猫权限"
            description="私人分析与关系建议分别管理"
          />
          {demo ? (
            <p className="permission-details">演示模式不执行真实退出或删除。</p>
          ) : (
            <Leave id={id} />
          )}
        </>
      )}
    </div>
  );
}
