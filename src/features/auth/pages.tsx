import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useApp } from "../../app/provider";
import { PrivacyControls } from "./privacy";
import { ProfileEditor, ProfileSummaryCard } from "./profile";
import { NoticeBannerCard } from "./feedback";
import { ReviewEntrypoints } from "../reviews/entrypoints";
import { FeatureRow } from "../../components/page-primitives";
import { Icon } from "../../components/ui/icons";
import { ThemeSetting } from "./appearance";
import { ModelSettingsRow } from "../assistant/chat/model-settings";
import { useConfirm } from "../../components/confirmation";
import { usePreferenceState } from "../memory/service";

export function PrivacyPage() {
  const confirm = useConfirm();
  const { logout } = useApp();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  return (
    <div className="d1-privacy-page">
      <div className="prototype-top">
        <Link className="back" to="/settings">
          <Icon name="back" size={17} /> 我的
        </Link>
      </div>
      <h1 className="d1-agreements-title">我的数据</h1>

      <section className="d1-privacy-scope" aria-label="数据可见范围">
        <header className="d1-privacy-scope-head">
          <h2>可见范围</h2>
          <span className="d1-privacy-scope-hint">隐私边界</span>
        </header>
        <div className="d1-privacy-scope-list">
          <div className="d1-privacy-row">
            <span className="d1-privacy-row-left">
              <span className="d1-privacy-icon is-private" aria-hidden="true">
                <Icon name="notes" size={16} />
              </span>
              <strong>个人备忘</strong>
            </span>
            <span className="d1-privacy-pill is-private">仅自己可见</span>
          </div>
          <div className="d1-privacy-row">
            <span className="d1-privacy-row-left">
              <span className="d1-privacy-icon is-private" aria-hidden="true">
                <Icon name="wave" size={16} />
              </span>
              <strong>空间情绪海</strong>
            </span>
            <span className="d1-privacy-pill is-private">原文仅自己可见</span>
          </div>
          <div className="d1-privacy-row">
            <span className="d1-privacy-row-left">
              <span className="d1-privacy-icon is-shared" aria-hidden="true">
                <Icon name="words" size={16} />
              </span>
              <strong>心意卡与共同决定</strong>
            </span>
            <span className="d1-privacy-pill is-shared">双方可见</span>
          </div>
        </div>
      </section>

      <div className="section-heading">
        <h2>权限管理</h2>
      </div>
      <div className="d1-group">
        <FeatureRow
          to="/settings/ai"
          icon="lock"
          title="授权设置"
          description="管理 AI 分析、回顾与记忆权限"
        />
      </div>

      <div className="section-heading">
        <h2>账户与数据</h2>
      </div>
      <div className="d1-group d1-privacy-actions-group">
        <PrivacyControls />
        <button
          type="button"
          className="privacy-action-card privacy-signout"
          onClick={async () => {
            if (!(await confirm("退出后需要重新登录才能继续使用。确认退出？")))
              return;
            try {
              await logout();
              navigate("/welcome");
            } catch {
              setError("退出失败，请检查网络后重试。");
            }
          }}
        >
          <span className="privacy-action-symbol">
            <Icon name="logout" size={19} />
          </span>
          <span className="privacy-action-copy">
            <strong>退出登录</strong>
            <small>安全退出当前账户</small>
          </span>
          <Icon name="next" size={16} />
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

function PersonalMemoryRow() {
  const query = usePreferenceState("overview");
  const pendingCount = Math.max(
    0,
    Number(query.data?.pending_portrait_count ?? 0) || 0,
  );
  if (pendingCount <= 0) {
    return (
      <FeatureRow
        to="/settings/memory"
        icon="notes"
        title="个人记忆"
        description="用户偏好与个人画像"
      />
    );
  }
  return (
    <Link className="prototype-feature" to="/settings/memory">
      <span className="feature-figure">
        <Icon name="notes" size={24} />
      </span>
      <span>
        <strong>个人记忆</strong>
        <small>用户偏好与个人画像</small>
      </span>
      <span className="d1-mem-pill is-pending">{pendingCount} 条待确认</span>
      <Icon name="next" size={16} />
    </Link>
  );
}

export function Settings() {
  return (
    <div className="settings-home">
      <h1>我的</h1>
      <ProfileSummaryCard />
      <NoticeBannerCard />
      <div className="section-heading">
        <h2>回顾与整理</h2>
      </div>
      <ReviewEntrypoints />
      <div className="section-heading">
        <h2>记忆管理</h2>
      </div>
      <div className="d1-group">
        <PersonalMemoryRow />
        <FeatureRow
          to="/settings/memory/spaces"
          icon="spaces"
          title="空间记忆"
          description="从共同经历中形成的相处模式"
        />
      </div>
      <div className="section-heading">
        <h2>数据与隐私</h2>
      </div>
      <div className="d1-group">
        <FeatureRow
          to="/settings/ai"
          icon="agent"
          title="分析与回顾"
          description="开启或关闭 AI 分析与来信"
        />
        <ModelSettingsRow />
        <FeatureRow
          to="/settings/privacy"
          icon="lock"
          title="我的数据"
          description="导出记录、删除数据并注销"
        />
      </div>
      <div className="section-heading">
        <h2>外观与说明</h2>
      </div>
      <div className="d1-group">
        <ThemeSetting />
        <FeatureRow
          to="/guide"
          icon="wave"
          title="查看首次使用引导"
          description="重新了解知间的隐私与相处方式"
        />
      </div>
    </div>
  );
}

export function ProfilePage() {
  return (
    <div className="profile-page d1-profile-page">
      <div className="prototype-top">
        <Link className="back" to="/settings">
          <Icon name="back" size={17} /> 我的
        </Link>
      </div>
      <h1 className="d1-agreements-title">我的资料</h1>
      <ProfileEditor />
    </div>
  );
}
