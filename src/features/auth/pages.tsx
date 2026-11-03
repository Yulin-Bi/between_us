import { useState, useRef, useEffect } from "react";
import { Link, useNavigate, useLocation } from "react-router-dom";
import { useApp } from "../../app/provider";
import { demo, supabase, configError } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { CloudPrivacy } from "./privacy";
import { seed, storageKey } from "../demo/service";
import { ProfileEditor, ProfileSummaryCard } from "./profile";
import { ReviewEntrypoints } from "../reviews/pages";
import { FeatureRow, PageIntro } from "../../components/prototype";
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
  const cooldownKey = signup ? "auth-signup-retry-after" : "auth-login-retry-after";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const submitting = useRef(false);
  const [cooldown, setCooldown] = useState(0);
  const coolDown = () => { sessionStorage.setItem(cooldownKey, String(Date.now() + 60000)); setCooldown(60); };
  useEffect(() => {
    const tick = () => { const until = Number(sessionStorage.getItem(cooldownKey) ?? 0); setCooldown(Math.max(0, Math.ceil((until - Date.now()) / 1000))); };
    tick(); const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [cooldownKey]);
  const navigate = useNavigate();
  const returnTo =
    typeof location.state?.returnTo === "string" &&
    location.state.returnTo.startsWith("/join#")
      ? location.state.returnTo
      : "/spaces";
  return (
    <section className={"welcome form " + (signup ? "auth-register" : "auth-login")}>
      <div className="auth-artscene">
        <span className="auth-brand">
          <img
            className="auth-logo-light"
            src="/assets/brand/logo/logo-horizontal-light.png"
            alt="知间 between us"
          />
          <img
            className="auth-logo-dark"
            src="/assets/brand/logo/logo-horizontal-dark.png"
            alt=""
            aria-hidden="true"
          />
        </span>
        <img
          className="auth-scene-day"
          src="/assets/dogcat/scenes/auth-scene-day.png"
          alt=""
        />
        <img
          className="auth-scene-night"
          src="/assets/dogcat/scenes/auth-scene-night.png"
          alt=""
        />
      </div>
      {signup && (
        <Link className="back" to="/login">
          <Icon name="back" size={17} /> 返回登录
        </Link>
      )}
      <small className="page-kicker">{signup ? "YOUR OWN SPACE" : "WELCOME TO ZHIJIAN"}</small>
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
      {location.state?.emailCallback && <p role="status">{location.state.emailCallback === "error" ? "确认链接已失效或未完成，请重新申请确认邮件。" : "已返回知间，请使用已确认的邮箱和密码登录。"}</p>}
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault();
          if (submitting.current || (!signup && Number(sessionStorage.getItem(cooldownKey) ?? 0) > Date.now())) return;
          if (demo) {
            setMessage("当前为本机演示，不会提交账号。请使用下方的演示入口。");
            return;
          }
          if (!supabase) return;
          const client = supabase;
          submitting.current = true;
          setBusy(true);
          setMessage("");
          try {
            if (signup) {
              if (!codeSent) {
                setMessage("请先点击「发送验证码」，收到邮件后再完成注册。");
                return;
              }
              const { error } = await client.auth.verifyOtp({
                email,
                token: code,
                type: "signup",
              });
              if (error) {
                const stale =
                  error.code === "otp_expired" ||
                  /otp|expired|invalid/i.test(error.message);
                setMessage(
                  stale
                    ? "验证码不正确或已过期，请重新输入，或重新发送。"
                    : authErrorMessage(error, "signup"),
                );
              } else navigate(returnTo);
            } else {
              const { error } = await client.auth.signInWithPassword({
                email,
                password,
              });
              if (authIsRateLimited(error)) coolDown();
              if (error) setMessage(authErrorMessage(error, "login"));
              else navigate(returnTo);
            }
          } catch (error) {
            if (!signup && authIsRateLimited(error)) coolDown();
            setMessage(authErrorMessage(error, signup ? "signup" : "login"));
          } finally { submitting.current = false; setBusy(false); }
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
                maxLength={8}
                required
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                placeholder="输入 8 位验证码"
              />
              <button
                type="button"
                className="code-send"
                disabled={busy || cooldown > 0}
                onClick={async () => {
                  if (!supabase) return;
                  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
                    setMessage("请先填写有效的邮箱地址。");
                    return;
                  }
                  if (password.length < 8) {
                    setMessage("请先设置至少 8 位的密码。");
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
                      setMessage("验证码已发送，请查看邮箱（也看看垃圾邮件箱）。");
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
        ) : <span aria-hidden="true" />}
        <button
          type="button"
          className="auth-text-action"
          onClick={() => {
            setMessage("");
            navigate(signup ? "/login" : "/register", { state: location.state });
          }}
        >
          {signup ? "已有账号，去登录" : "创建账号"}
        </button>
      </div>
      {demo && (
        <>
          <div className="auth-divider">或</div>
          <Button asChild variant="outline">
            <Link to="/spaces">无需登录，直接预览全部页面</Link>
          </Button>
          <small>本机演示，不会创建账号或上传内容。</small>
        </>
      )}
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
  const coolDown = () => { sessionStorage.setItem(cooldownKey, String(Date.now() + 60000)); setCooldown(60); };
  useEffect(() => {
    const tick = () => { const until = Number(sessionStorage.getItem(cooldownKey) ?? 0); setCooldown(Math.max(0, Math.ceil((until - Date.now()) / 1000))); };
    tick(); const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, []);
  const navigate = useNavigate();
  const explain = (error: unknown) => {
    const e = error as { status?: number; message?: string } | null;
    if (authIsRateLimited(error)) return "发送过于频繁，请稍候再试；连续点击不会加快发送。";
    if (e?.status === 0 || /network|fetch|timeout/i.test(e?.message ?? "")) return "网络连接失败，请稍后重试。";
    return authErrorMessage(error, "signup");
  };
  return (
    <section className="welcome form auth-reset">
      <div className="auth-artscene">
        <span className="auth-brand">
          <img
            className="auth-logo-light"
            src="/assets/brand/logo/logo-horizontal-light.png"
            alt="知间 between us"
          />
          <img
            className="auth-logo-dark"
            src="/assets/brand/logo/logo-horizontal-dark.png"
            alt=""
            aria-hidden="true"
          />
        </span>
        <img
          className="auth-scene-day"
          src="/assets/dogcat/scenes/auth-scene-day.png"
          alt=""
        />
        <img
          className="auth-scene-night"
          src="/assets/dogcat/scenes/auth-scene-night.png"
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
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault();
          if (demo) {
            setMessage("当前为本机演示，不会重置密码。");
            return;
          }
          if (!supabase) return;
          if (!codeSent) {
            setMessage("请先点击「发送验证码」，收到邮件后再重置。");
            return;
          }
          const client = supabase;
          setBusy(true);
          setMessage("");
          try {
            const { error } = await client.auth.verifyOtp({
              email,
              token: code,
              type: "recovery",
            });
            if (error) {
              const stale =
                error.code === "otp_expired" ||
                /otp|expired|invalid/i.test(error.message);
              setMessage(
                stale
                  ? "验证码不正确或已过期，请重新输入，或重新发送。"
                  : explain(error),
              );
            } else {
              const { error: updateError } = await client.auth.updateUser({
                password,
              });
              if (updateError) setMessage(authErrorMessage(updateError, "profile"));
              else navigate("/spaces");
            }
          } catch (error) {
            setMessage(explain(error));
          } finally {
            setBusy(false);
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
              maxLength={8}
              required
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              placeholder="输入 8 位验证码"
            />
            <button
              type="button"
              className="code-send"
              disabled={busy || cooldown > 0}
              onClick={async () => {
                if (!supabase) return;
                if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
                  setMessage("请先填写有效的邮箱地址。");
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
                    setMessage("验证码已发送，请查看邮箱（也看看垃圾邮件箱）。");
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
      <div className="auth-inline-actions">
        <span aria-hidden="true" />
        <button
          type="button"
          className="auth-text-action"
          onClick={() => {
            setMessage("");
            navigate("/login");
          }}
        >
          返回登录
        </button>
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
    <>
      <PageIntro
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
      <p className="privacy-management-copy">你的记录由你保管，导出与删除均由你主动发起。重要操作会再次确认。</p>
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
        {demo ? (
          <button
            type="button"
            className="privacy-action-card danger"
            onClick={async () => {
              if (await confirm("清除本浏览器所有演示笔记和议题？")) {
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
            <span className="privacy-action-symbol"><Icon name="trash" size={22}/></span>
            <span className="privacy-action-copy"><strong>清空本机演示数据</strong><small>仅清除本地演示记录</small></span>
            <Icon name="next" size={17}/>
          </button>
        ) : (
          <CloudPrivacy />
        )}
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
          <span className="privacy-action-symbol"><Icon name="logout" size={20} /></span>
          <span className="privacy-action-copy"><strong>退出登录</strong><small>安全退出当前账户</small></span>
          <Icon name="next" size={17} />
        </button>
        {error && <p role="alert">{error}</p>}
      </section>
    </>
  );
}

export function Settings() {
  return (
    <div className="settings-home">
      <small className="page-kicker">MY LITTLE LIFE</small>
      <h1>我的</h1>
      <p className="page-intro">管理生活记录与隐私选择。</p>
      <ProfileSummaryCard />
      <div className="section-heading">
        <h2>回顾与整理</h2>
      </div>
      <ReviewEntrypoints />
      <div className="section-heading">
        <h2>记忆管理</h2>
      </div>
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
      <div className="section-heading">
        <h2>数据与隐私</h2>
      </div>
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
          <Icon name="info" size={17} />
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
        title="我的资料"
        description="简单、清晰地管理自己的公开身份。"
        to="/settings"
        back="我的"
      />
      <ProfileEditor />
    </div>
  );
}
