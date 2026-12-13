import { useState, useRef, useEffect } from "react";
import { Link, useNavigate, useLocation } from "react-router-dom";
import { useApp } from "../../app/provider";
import { supabase, configError } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { seed, storageKey } from "../demo/service";
import { ProfileEditor, ProfileSummaryCard } from "./profile";
import { NoticeBannerCard } from "./feedback";
import { ReviewEntrypoints } from "../reviews/pages";
import { FeatureRow } from "../../components/prototype";
import { Icon } from "../../components/ui/icons";
import { ThemeSetting } from "./appearance";
import { memoStorageKey } from "../memo/service";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
import { Capacitor } from "@capacitor/core";
import { nativeAuthRedirect } from "../../lib/native-links";
import { authErrorMessage, authIsRateLimited } from "../../lib/auth-errors";
export function Welcome() {
  const location = useLocation();
  const signup = location.pathname === "/register";
  const cooldownKey = signup
    ? "auth-signup-retry-after"
    : "auth-login-retry-after";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const submitting = useRef(false);
  const [cooldown, setCooldown] = useState(0);
  const coolDown = () => {
    sessionStorage.setItem(cooldownKey, String(Date.now() + 60000));
    setCooldown(60);
  };
  useEffect(() => {
    const tick = () => {
      const until = Number(sessionStorage.getItem(cooldownKey) ?? 0);
      setCooldown(Math.max(0, Math.ceil((until - Date.now()) / 1000)));
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [cooldownKey]);
  const navigate = useNavigate();
  return (
    <section
      className={"welcome form " + (signup ? "auth-register" : "auth-login")}
    >
      <div className="auth-artscene">
        <span className="auth-brand">
          <img
            className="auth-logo-light"
            src="/assets/brand/logo/logo-horizontal-light.webp"
            alt="知间 between us"
          />
          <img
            className="auth-logo-dark"
            src="/assets/brand/logo/logo-horizontal-dark.webp"
            alt=""
            aria-hidden="true"
          />
        </span>
        <img
          className="auth-scene-day"
          src="/assets/dogcat/scenes/auth-scene-day.webp"
          alt=""
        />
        <img
          className="auth-scene-night"
          src="/assets/dogcat/scenes/auth-scene-night.webp"
          alt=""
        />
      </div>
      {signup && (
        <Link className="back" to="/login">
          <Icon name="back" size={17} /> 返回登录
        </Link>
      )}
      <small className="page-kicker">
        {signup ? "YOUR OWN SPACE" : "WELCOME TO ZHIJIAN"}
      </small>
      <h1>
        {signup ? (
          <>
            给自己，
            <br />
            留一个小小的角落。
          </>
        ) : (
          <>
            好久不见，
            <br />
            今天也有好天气。
          </>
        )}
      </h1>
      <p>
        {signup
          ? "创建账号后，就可以开始记录生活。"
          : "记下自己的日常，也把重要的人放在心上。"}
      </p>
      {location.state?.emailCallback && (
        <p role="status">
          {location.state.emailCallback === "error"
            ? "确认链接已失效或未完成，请重新申请确认邮件。"
            : "已返回知间，请使用已确认的邮箱和密码登录。"}
        </p>
      )}
      <div className="d1-auth-card">
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (
              submitting.current ||
              (!signup &&
                Number(sessionStorage.getItem(cooldownKey) ?? 0) > Date.now())
            )
              return;
            {
              setMessage("当前为本机原型，点击下方按钮即可直接体验全部页面。");
              return;
            }
          }}
        >
          <label>
            邮箱
            <input
              type="email"
              autoComplete="email"
              placeholder="hello@example.com"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label>
            密码
            <input
              type="password"
              required
              minLength={8}
              autoComplete={signup ? "new-password" : "current-password"}
              placeholder={signup ? "至少 8 位" : "输入密码"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {signup && (
            <label>
              验证码
              <span className="code-row">
                <input
                  className="code-input"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                  placeholder="输入 6 位验证码"
                />
                <button
                  type="button"
                  className="code-send"
                  disabled={busy || cooldown > 0}
                  onClick={async () => {
                    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
                      setMessage("请先填写有效的邮箱地址。");
                      return;
                    }
                    if (password.length < 8) {
                      setMessage("请先设置至少 8 位的密码。");
                      return;
                    }
                    if (!supabase) {
                      coolDown();
                      setCodeSent(true);
                      setMessage("原型模式：已模拟发送 6 位验证码至邮箱。");
                      return;
                    }
                    const client = supabase;
                    setBusy(true);
                    setMessage("");
                    try {
                      const { error } = await client.auth.signUp({
                        email,
                        password,
                        options: {
                          emailRedirectTo: Capacitor.isNativePlatform()
                            ? nativeAuthRedirect
                            : window.location.origin + "/login",
                        },
                      });
                      coolDown();
                      if (error) setMessage(authErrorMessage(error, "signup"));
                      else {
                        setCodeSent(true);
                        setMessage(
                          "验证码已发送，请查看邮箱（也看看垃圾邮件箱）。",
                        );
                      }
                    } catch (error) {
                      coolDown();
                      setMessage(authErrorMessage(error, "signup"));
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {cooldown > 0
                    ? `重发 ${cooldown}s`
                    : codeSent
                      ? "重新发送"
                      : "发送验证码"}
                </button>
              </span>
            </label>
          )}
          <Button disabled={busy || !!configError}>
            {busy ? "请稍候…" : signup ? "立即注册" : "登录"}
          </Button>
        </form>
        <div className="auth-inline-actions">
          {!signup ? (
            <button
              type="button"
              className="auth-text-action"
              onClick={() => {
                setMessage("");
                navigate("/reset");
              }}
            >
              忘记密码？
            </button>
          ) : (
            <span aria-hidden="true" />
          )}
          <button
            type="button"
            className="auth-text-action"
            onClick={() => {
              setMessage("");
              navigate(signup ? "/login" : "/register", {
                state: location.state,
              });
            }}
          >
            {signup ? "已有账号，去登录" : "创建账号"}
          </button>
        </div>
      </div>
      {
        <>
          <div className="auth-divider">或</div>
          <Button asChild variant="outline">
            <Link to="/spaces">无需登录，直接预览全部页面</Link>
          </Button>
          <small>本机演示，不会创建账号或上传内容。</small>
        </>
      }
      {(configError || message) && <p role="alert">{configError || message}</p>}
    </section>
  );
}
/** 找回密码：与注册页同一版式（邮箱 / 重设密码 / 验证码 + 发送），走 recovery 邮件 OTP。 */
export function PasswordReset() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const cooldownKey = "auth-reset-retry-after";
  const coolDown = () => {
    sessionStorage.setItem(cooldownKey, String(Date.now() + 60000));
    setCooldown(60);
  };
  useEffect(() => {
    const tick = () => {
      const until = Number(sessionStorage.getItem(cooldownKey) ?? 0);
      setCooldown(Math.max(0, Math.ceil((until - Date.now()) / 1000)));
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, []);
  const explain = (error: unknown) => {
    const e = error as {
      status?: number;
      message?: string;
    } | null;
    if (authIsRateLimited(error))
      return "发送过于频繁，请稍候再试；连续点击不会加快发送。";
    if (e?.status === 0 || /network|fetch|timeout/i.test(e?.message ?? ""))
      return "网络连接失败，请稍后重试。";
    return authErrorMessage(error, "signup");
  };
  return (
    <section className="welcome form auth-reset">
      <div className="auth-artscene">
        <span className="auth-brand">
          <img
            className="auth-logo-light"
            src="/assets/brand/logo/logo-horizontal-light.webp"
            alt="知间 between us"
          />
          <img
            className="auth-logo-dark"
            src="/assets/brand/logo/logo-horizontal-dark.webp"
            alt=""
            aria-hidden="true"
          />
        </span>
        <img
          className="auth-scene-day"
          src="/assets/dogcat/scenes/auth-scene-day.webp"
          alt=""
        />
        <img
          className="auth-scene-night"
          src="/assets/dogcat/scenes/auth-scene-night.webp"
          alt=""
        />
      </div>
      <Link className="back" to="/login">
        <Icon name="back" size={17} /> 返回登录
      </Link>
      <small className="page-kicker">RESET YOUR PASSWORD</small>
      <h1>
        忘了也没关系，
        <br />
        重新设置就好。
      </h1>
      <p>输入邮箱收到的验证码，设置一个新密码。</p>
      <div className="d1-auth-card">
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            {
              setMessage("当前为本机原型，不会重置真实密码。");
              return;
            }
          }}
        >
          <label>
            邮箱
            <input
              type="email"
              autoComplete="email"
              placeholder="hello@example.com"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label>
            重设密码
            <input
              type="password"
              required
              minLength={8}
              autoComplete="new-password"
              placeholder="至少 8 位"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <label>
            验证码
            <span className="code-row">
              <input
                className="code-input"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                required
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                placeholder="输入 6 位验证码"
              />
              <button
                type="button"
                className="code-send"
                disabled={busy || cooldown > 0}
                onClick={async () => {
                  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
                    setMessage("请先填写有效的邮箱地址。");
                    return;
                  }
                  if (!supabase) {
                    coolDown();
                    setCodeSent(true);
                    setMessage("原型模式：已模拟发送 6 位重置验证码。");
                    return;
                  }
                  const client = supabase;
                  setBusy(true);
                  setMessage("");
                  try {
                    const { error } = await client.auth.resetPasswordForEmail(
                      email,
                      {
                        redirectTo: Capacitor.isNativePlatform()
                          ? nativeAuthRedirect
                          : window.location.origin + "/login",
                      },
                    );
                    coolDown();
                    if (error) setMessage(explain(error));
                    else {
                      setCodeSent(true);
                      setMessage(
                        "验证码已发送，请查看邮箱（也看看垃圾邮件箱）。",
                      );
                    }
                  } catch (error) {
                    coolDown();
                    setMessage(explain(error));
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {cooldown > 0
                  ? `重发 ${cooldown}s`
                  : codeSent
                    ? "重新发送"
                    : "发送验证码"}
              </button>
            </span>
          </label>
          <Button disabled={busy || !!configError}>
            {busy ? "请稍候…" : "立即重置"}
          </Button>
        </form>
      </div>
      {(configError || message) && <p role="alert">{configError || message}</p>}
    </section>
  );
}
export function PrivacyPage() {
  const confirm = useConfirm();
  const queries = useQueryClient();
  const { logout, update } = useApp();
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
            <span className="d1-privacy-pill is-private">仅自己可见</span>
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
        <button
          type="button"
          className="privacy-action-card danger"
          onClick={async () => {
            if (await confirm("清除本浏览器所有原型笔记和议题？")) {
              localStorage.removeItem(storageKey);
              localStorage.removeItem("between-demo-wishes-v1");
              localStorage.removeItem(memoStorageKey);
              localStorage.removeItem("between-demo-personal-memory-v1");
              queries.removeQueries({ queryKey: ["personal-memory"] });
              queries.removeQueries({ queryKey: ["personal-items"] });
              update(structuredClone(seed));
            }
          }}
        >
          <span className="privacy-action-symbol">
            <Icon name="trash" size={19} />
          </span>
          <span className="privacy-action-copy">
            <strong>重置示例数据</strong>
            <small>恢复初始演示内容</small>
          </span>
          <Icon name="next" size={16} />
        </button>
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
            <small>退出当前账户</small>
          </span>
          <Icon name="next" size={16} />
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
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
      <div className="d1-group">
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
