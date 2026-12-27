import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { invoke } from "../../lib/api";
import { useApp } from "../../app/provider";
import { sessionGuard } from "../../lib/session-boundary";
import { useQueryClient } from "@tanstack/react-query";
import { BrandIllustration } from "../../components/brand/assets";
import { useInvitations } from "./invite-service";
import { Capacitor } from "@capacitor/core";
import { invitationLink } from "../../lib/native-links";
import { Loading } from "../../components/ui/loading";
import { useSpaces } from "./service";
import { inviteCheckCode } from "../../lib/invitation-check";

const SHORT_CODE_RE = /^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}$/;

export function formatShortCodeInput(raw: string): string {
  const cleaned = raw.replace(/[^0-9A-Za-z]/g, "").toUpperCase().slice(0, 8);
  return cleaned.length > 4 ? `${cleaned.slice(0, 4)}-${cleaned.slice(4)}` : cleaned;
}

export function isValidShortCode(raw: string): boolean {
  return SHORT_CODE_RE.test(formatShortCodeInput(raw));
}

const inviteStatusText = {
  pending: "待接受",
  accepted: "已接受",
  revoked: "已撤销",
  expired: "已过期",
} as const;
const inviteStatusPill = {
  pending: "",
  accepted: "warm",
  revoked: "muted",
  expired: "muted",
} as const;

function useInviteCheck(token: string) {
  const [check, setCheck] = useState<{ token: string; code: string }>();
  useEffect(() => {
    if (!token) return;
    let current = true;
    void inviteCheckCode(token)
      .then((code) => {
        if (current) setCheck({ token, code });
      })
      .catch(() => {
        if (current) setCheck({ token, code: "" });
      });
    return () => { current = false; };
  }, [token]);
  return check?.token === token ? check.code : undefined;
}

export function Invite({
  id,
  hideHeading = false,
}: {
  id: string;
  hideHeading?: boolean;
}) {
  const space = useSpaces().spaces.find((row) => row.id === id);
  if (space?.pairing_locked) {
    return (
      <section className="invite-panel form">
        <p>这个空间已结束配对，不能再邀请新成员。请创建新的关系空间后再邀请对方。</p>
        <Link to="/spaces">返回关系空间，创建新空间</Link>
      </section>
    );
  }
  return <InviteForm key={id} id={id} hideHeading={hideHeading} />;
}

function InviteForm({ id, hideHeading }: { id: string; hideHeading: boolean }) {
  const [generated, setGenerated] = useState<{
    url: string;
    shortCode?: string;
    expiresAt: string;
    spaceId: string;
  }>();
  const { user } = useApp();
  const { query: invitations, refreshAfterChange } = useInvitations(id);
  const pendingInvite = invitations.data?.find(
    (invite) => invite.status === "pending",
  );
  const hasPending = !!pendingInvite;
  const link =
    generated?.spaceId === id &&
    invitations.data?.some(
      (invite) =>
        invite.status === "pending" &&
        new Date(invite.expires_at).getTime() ===
          new Date(generated.expiresAt).getTime(),
    )
      ? generated.url
      : "";
  const activeShortCode =
    (generated?.spaceId === id && link ? generated.shortCode : undefined) ??
    pendingInvite?.short_code ??
    "";
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const checkCode = useInviteCheck(link.split("#")[1] ?? "");

  const shareInvite = async () => {
    const text = activeShortCode
      ? link
        ? `来「知间」加入我们的专属关系空间吧！\n邀请码：${activeShortCode}\n或直接打开：${link}`
        : `来「知间」加入我们的专属关系空间吧！\n在 App「关系空间 → 凭邀请码加入」输入：${activeShortCode}`
      : `来「知间」加入我们的专属关系空间吧：${link}`;
    const shareText = checkCode ? text + "\n链接核对码：" + checkCode : text;
    if (typeof navigator !== "undefined" && typeof navigator.share === "function") {
      try {
        await navigator.share({
          title: "知间 · 关系空间邀请",
          text: shareText,
          url: link || undefined,
        });
        setMessage("已调起系统分享。");
        return;
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
      }
    }
    try {
      await navigator.clipboard.writeText(shareText);
      setMessage("已复制邀请文案，直接粘贴发送给对方吧。");
    } catch {
      setMessage("请手动复制邀请码或链接");
    }
  };

  return (
    <section className="invite-panel form">
      <BrandIllustration name="invitation" />
      {!hideHeading && <h3>邀请对方加入空间</h3>}
      <p>邀请 24 小时内有效，仅可使用一次。生成新邀请会自动撤销旧邀请。</p>
      <Button
        loading={busy}
        onClick={async () => {
          const current = sessionGuard(user);
          setBusy(true);
          setMessage("");
          try {
            const result = await invoke<{
              token: string;
              expiresAt: string;
              shortCode?: string;
            }>("relationships", {
              action: "invite",
              relationshipId: id,
            }, user);
            if (!current()) return;
            setGenerated({
              url: invitationLink(
                result.token,
                Capacitor.isNativePlatform(),
                location.origin,
              ),
              shortCode: result.shortCode,
              expiresAt: result.expiresAt,
              spaceId: id,
            });
            await refreshAfterChange(current);
          } catch (e) {
            setMessage(e instanceof Error ? e.message : "生成失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        {hasPending ? "重新生成邀请码" : "生成一次性邀请"}
      </Button>

      {!busy && activeShortCode && (
        <div className="d1-invite-code-card">
          <span className="d1-invite-code-label">8 位空间邀请码</span>
          <strong className="d1-invite-code-value" aria-label="空间邀请码">
            {activeShortCode}
          </strong>
          <small className="d1-invite-code-hint">
            对方在 App「关系空间 → 凭邀请码加入」输入即可直接加入
          </small>
          <div className="d1-invite-code-actions">
            <Button
              type="button"
              variant="outline"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(activeShortCode);
                  setMessage(`已复制邀请码 ${activeShortCode}。`);
                } catch {
                  setMessage("请手动复制邀请码");
                }
              }}
            >
              复制邀请码
            </Button>
            <Button type="button" onClick={() => void shareInvite()}>
              分享给对方
            </Button>
          </div>
        </div>
      )}

      {!busy && link && (
        <>
          <label>
            或复制邀请链接发送给对方
            <input readOnly value={link} />
          </label>
          {checkCode && <small>链接核对码 {checkCode} · 请与对方核对</small>}
          <Button
            variant="outline"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(link);
                setMessage("已复制链接，请自行发送。");
              } catch {
                setMessage("请手动复制链接");
              }
            }}
          >
            复制邀请链接
          </Button>
        </>
      )}
      {
        <>
          {invitations.isLoading && <Loading variant="list" count={2} label="正在读取邀请状态" />}
          {invitations.error && (
            <p role="alert">
              {invitations.error.message}
              <button
                className="text-action"
                onClick={() => void invitations.refetch()}
              >
                重试
              </button>
            </p>
          )}
          {!invitations.isLoading &&
            !invitations.error &&
            invitations.data?.length === 0 && <p>还没有发出过邀请。</p>}
          {hasPending && !link && !activeShortCode && (
            <p>
              有一份邀请正在等待接受。原链接仅在生成时展示；如需再次分享，请生成新邀请，旧链接会失效。
            </p>
          )}
          <Button
            variant="ghost"
            disabled={busy || (!hasPending && !invitations.error)}
            onClick={async () => {
              const current = sessionGuard(user);
              setBusy(true);
              setMessage("");
              try {
                await invoke("relationships", {
                  action: "revoke-invite",
                  relationshipId: id,
                }, user);
                if (!current()) return;
                setGenerated(undefined);
                setMessage("未使用的邀请已撤销");
                await refreshAfterChange(current);
              } catch (e) {
                setMessage(e instanceof Error ? e.message : "撤销失败，请重试");
              } finally {
                setBusy(false);
              }
            }}
          >
            撤销未使用的邀请
          </Button>
          {!!invitations.data?.length && (
            <section className="invite-history" aria-label="最近邀请记录">
              <div className="invite-history-head">
                <h4>最近邀请记录</h4>
                <small>最多 10 条</small>
              </div>
              <ul>
                {invitations.data.map((invite) => (
                  <li key={invite.id}>
                    <span className={"pill " + inviteStatusPill[invite.status]}>
                      {inviteStatusText[invite.status]}
                    </span>
                    <span className="invite-history-times">
                      <span>
                        创建于{" "}
                        {new Date(invite.created_at).toLocaleString("zh-CN")}
                      </span>
                      {invite.status === "pending" && (
                        <span>
                          有效期至{" "}
                          {new Date(invite.expires_at).toLocaleString("zh-CN")}
                        </span>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      }
      {message && <p role="status">{message}</p>}
    </section>
  );
}

export function Join() {
  const { hash } = useLocation();
  return <JoinForm key={hash} hash={hash} />;
}

function JoinForm({ hash }: { hash: string }) {
  const { user } = useApp();
  const token = hash.slice(1);
  const hasHexToken = /^[a-f0-9]{64}$/.test(token);
  const checkCode = useInviteCheck(hasHexToken ? token : "");
  const [codeInput, setCodeInput] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const client = useQueryClient();
  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  // The browser updates its hash before React commits the new route.
  const current = () => active.current && window.location.hash === hash;

  const canSubmit = hasHexToken ? !!checkCode : isValidShortCode(codeInput);

  const handleJoin = async () => {
    if (!canSubmit || busy || !current()) return;
    const sameUser = sessionGuard(user);
    setBusy(true);
    setMessage("");
    try {
      const result = await invoke<{ id: string }>(
        "relationships",
        hasHexToken
          ? { action: "accept", token }
          : { action: "accept", code: formatShortCodeInput(codeInput) },
        user,
      );
      if (!sameUser()) return;
      await client.invalidateQueries({ queryKey: ["spaces", user] });
      if (sameUser() && current()) navigate("/spaces/" + result.id, { replace: true });
    } catch (e) {
      if (current()) setMessage(e instanceof Error ? e.message : "加入失败");
    } finally {
      if (current()) setBusy(false);
    }
  };

  return (
    <div className="join-panel form join-v18">
      <small className="page-kicker">AN INVITATION FOR YOU</small>
      <div className="join-visual">
        <BrandIllustration name="invitation" />
      </div>
      <h1>
        有一份邀请，
        <br />
        正在等你。
      </h1>
      <p className="join-subtitle">对方想和你共建一个属于彼此的关系空间。</p>
      <div className="join-assurance">
        <strong>一起的事，共同决定。</strong>
        <span>加入后可以交换心意、商量安排；你的私人记录仍只有自己可见。</span>
      </div>

      {hasHexToken ? (
        <p role="status">
          {checkCode === undefined ? "正在核对邀请链接…" : checkCode
            ? <>链接核对码 <strong>{checkCode}</strong>，请与邀请人确认一致后再加入。</>
            : "无法生成链接核对码，请向邀请人索取 8 位空间邀请码。"}
        </p>
      ) : (
        <label className="d1-join-code-field">
          输入 8 位空间邀请码
          <input
            type="text"
            inputMode="text"
            autoCapitalize="characters"
            autoCorrect="off"
            spellCheck={false}
            maxLength={9}
            disabled={busy}
            placeholder="如 AB2C-9XYZ"
            value={codeInput}
            onChange={(e) => setCodeInput(formatShortCodeInput(e.target.value))}
          />
        </label>
      )}

      <Button disabled={!canSubmit} loading={busy} onClick={() => void handleJoin()}>
        我愿意加入这个空间
      </Button>
      {message && <p role="alert">{message}</p>}
      <Link to="/spaces" className="join-decline">
        暂不参与
      </Link>
    </div>
  );
}
