import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { PrivacyControls } from "./privacy";
import { ProfileEditor, ProfileSummaryCard } from "./profile";
import { ReviewEntrypoints } from "../reviews/entrypoints";
import {
  FeatureRow,
  PageHeader,
  PageIntro,
} from "../../components/page-primitives";
import { Icon } from "../../components/ui/icons";
import { ThemeSetting } from "./appearance";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
export function PrivacyPage() {
  const confirm = useConfirm();
  useQueryClient();
  const { logout } = useApp();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  return (
    <>
      <PageIntro
        kicker="DATA & SAFETY"
        title="我的数据"
        description="私人内容属于你，共享内容由你确认。"
        to="/settings"
        back="我的"
      />
      <div className="card privacy-explainer">
        <h2>谁能看到什么？</h2>
        <div className="step-row">
          <span className="step-index">
            <Icon name="notes" size={16} />
          </span>
          <div>
            <strong>个人备忘</strong>
            <p>只有你能看到，是否用于分析由全局权限决定。</p>
          </div>
        </div>
        <div className="step-row">
          <span className="step-index">
            <Icon name="wave" size={16} />
          </span>
          <div>
            <strong>关系空间 · 情绪海</strong>
            <p>属于你的私人文字，对方无法直接浏览。</p>
          </div>
        </div>
        <div className="step-row">
          <span className="step-index">
            <Icon name="words" size={16} />
          </span>
          <div>
            <strong>心意卡与共同提案</strong>
            <p>确认发送的卡片正文和共同提案是共享内容。</p>
          </div>
        </div>
      </div>
      <div className="section-heading">
        <h2>数据管理方式</h2>
      </div>
      <p className="privacy-management-copy">
        你的记录由你保管，导出与删除均由你主动发起。重要操作会再次确认。
      </p>
      <div className="section-heading">
        <h2>数据授权管理</h2>
      </div>
      <FeatureRow
        to="/settings/ai"
        icon="lock"
        title="查看 Mango 授权设置"
        description="一次设置，随时调整"
      />
      <section className="settings-group privacy-actions-group">
        {<PrivacyControls />}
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
            <Icon name="logout" size={20} />
          </span>
          <span className="privacy-action-copy">
            <strong>退出登录</strong>
            <small>安全退出当前账户</small>
          </span>
          <Icon name="next" size={16} />
        </button>
        {error && <p role="alert">{error}</p>}
      </section>
    </>
  );
}
export function Settings() {
  return (
    <div className="settings-home">
      <PageHeader
        kicker="MY LITTLE LIFE"
        title="我的"
        intro="管理生活记录与隐私选择。"
      />
      <ProfileSummaryCard />
      <div className="section-heading">
        <h2>回顾与整理</h2>
      </div>
      <ReviewEntrypoints />
      <div className="section-heading">
        <h2>记忆管理</h2>
      </div>
      <div className="settings-pair">
        <FeatureRow
          to="/settings/memory"
          icon="notes"
          title="个人记忆"
          description="用户偏好与个人画像"
        />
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
      <div className="settings-pair">
        <FeatureRow
          to="/settings/ai"
          icon="agent"
          title="分析与回顾"
          description="开启或关闭 AI 分析与来信"
        />
        <FeatureRow
          to="/settings/privacy"
          icon="lock"
          title="我的数据"
          description="导出记录、删除数据并注销"
        />
      </div>
      <div className="section-heading">
        <h2>反馈与说明</h2>
      </div>
      <FeatureRow
        to="/settings/feedback"
        icon="info"
        title="开发阶段说明"
        description="服务器情况与反馈邮箱"
      />
      <div className="section-heading">
        <h2>外观</h2>
      </div>
      <ThemeSetting />
      <div className="line" />
      <Button asChild variant="ghost">
        <Link to="/guide">
          <Icon name="info" size={16} />
          查看首次使用引导
        </Link>
      </Button>
    </div>
  );
}
export function ProfilePage() {
  return (
    <div className="profile-page">
      <PageIntro
        kicker="MY PROFILE"
        title="我的资料"
        description="简单、清晰地管理自己的公开身份。"
        to="/settings"
        back="我的"
      />
      <ProfileEditor />
    </div>
  );
}
