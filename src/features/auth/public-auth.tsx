import { useState, useRef, useEffect } from "react";
import { Link, useNavigate, useLocation } from "react-router-dom";
import { supabase, configError } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { Capacitor } from "@capacitor/core";
import { nativeAuthRedirect } from "../../lib/native-links";
import { authErrorMessage, authIsRateLimited } from "../../lib/auth-errors";
/**
 * 登录 / 注册 / 重置共用同一个首屏画面。
 * 亮暗两套图都留在 DOM 里由 CSS 切换，但都标 `loading="lazy"`：
 * 被 `display:none` 隐藏的那张不会下载，只有当前主题的那张真正请求。
 */
function AuthArtScene() {
  return (
    <div className="auth-artscene">
      <span className="auth-brand">
        <img
          className="auth-logo-light"
          src="/assets/brand/logo/logo-horizontal-light.webp"
          alt="知间 between us"
          width={400}
          height={171}
          loading="lazy"
          decoding="async"
        />
        <img
          className="auth-logo-dark"
          src="/assets/brand/logo/logo-horizontal-dark.webp"
          alt=""
          aria-hidden="true"
          width={400}
          height={171}
          loading="lazy"
          decoding="async"
        />
      </span>
      <img
        className="auth-scene-day"
        src="/assets/dogcat/scenes/auth-scene-day.webp"
        alt=""
        width={1200}
        height={800}
        loading="lazy"
        decoding="async"
      />
      <img
        className="auth-scene-night"
        src="/assets/dogcat/scenes/auth-scene-night.webp"
        alt=""
        width={1200}
        height={800}
        loading="lazy"
        decoding="async"
      />
    </div>
  );
}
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
  const returnTo =
    typeof location.state?.returnTo === "string" &&
    location.state.returnTo.startsWith("/join#")
      ? location.state.returnTo
      : "/spaces";
  return (
    <section
      className={"welcome form " + (signup ? "auth-register" : "auth-login")}
    >
      <AuthArtScene />
      <div className="auth-panel">
        {signup && (
          <Link className="back" to="/login">
            <Icon name="back" size={16} /> 返回登录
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
            } finally {
              submitting.current = false;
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
              disabled={busy || (signup && codeSent)}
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
              disabled={busy || (signup && codeSent)}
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
                  minLength={6}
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
                      const { data, error } = await client.auth.signUp({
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
                      else if (
                        data.user &&
                        Array.isArray(data.user.identities) &&
                        data.user.identities.length === 0
                      ) {
                        setMessage(
                          "该邮箱已注册，请直接返回登录；如忘记密码可点击重置密码。",
                        );
                      } else {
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
          {signup && codeSent && (
            <button
              type="button"
              className="auth-text-action"
              disabled={busy}
              onClick={() => {
                setCodeSent(false);
                setCode("");
                setPassword("");
                setMessage("修改后请重新发送验证码。");
              }}
            >
              修改邮箱或密码
            </button>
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
              setCodeSent(false);
              setCode("");
              setPassword("");
              navigate(signup ? "/login" : "/register", {
                state: location.state,
              });
            }}
          >
            {signup ? "已有账号，去登录" : "创建账号"}
          </button>
        </div>

        {(configError || message) && (
          <p role="alert">{configError || message}</p>
        )}
      </div>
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
  const navigate = useNavigate();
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
      <AuthArtScene />
      <div className="auth-panel">
        <Link className="back" to="/login">
          <Icon name="back" size={16} /> 返回登录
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
                if (updateError)
                  setMessage(authErrorMessage(updateError, "profile"));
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
                minLength={6}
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
        {(configError || message) && (
          <p role="alert">{configError || message}</p>
        )}
      </div>
    </section>
  );
}
