import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { invoke } from "../../lib/api";
import { useQueryClient } from "@tanstack/react-query";
import { BrandIllustration } from "../../components/brand/assets";
import { useInvitations } from "./invite-service";
import { Capacitor } from "@capacitor/core";
import { invitationLink } from "../../lib/native-links";
import { Loading } from "../../components/ui/loading";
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
export function Invite({
  id,
  hideHeading = false,
}: {
  id: string;
  hideHeading?: boolean;
}) {
  const [generated, setGenerated] = useState<{
    url: string;
    expiresAt: string;
    spaceId: string;
  }>();
  const invitations = useInvitations(id);
  const hasPending =
    invitations.data?.some((invite) => invite.status === "pending") ?? false;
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
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <section className="invite-panel form">
      <BrandIllustration name="invitation" />
      {!hideHeading && <h3>邀请对方加入空间</h3>}
      <p>邀请 24 小时内有效，仅可使用一次。创建新邀请会撤销旧链接。</p>
      <Button
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setMessage("");
          try {
            const result = await invoke<{
              token: string;
              expiresAt: string;
            }>("relationships", {
              action: "invite",
              relationshipId: id,
            });
            setGenerated({
              url: invitationLink(
                result.token,
                Capacitor.isNativePlatform(),
                location.origin,
              ),
              expiresAt: result.expiresAt,
              spaceId: id,
            });
            await invitations.refetch();
          } catch (e) {
            setMessage(e instanceof Error ? e.message : "生成失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        {busy ? "正在处理…" : "生成一次性邀请"}
      </Button>
      {link && (
        <>
          <label>
            复制链接并自行发送给对方
            <input readOnly value={link} />
          </label>
          <Button
            variant="outline"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(link);
                setMessage("已复制，请自行发送。");
              } catch {
                setMessage("请手动复制链接");
              }
            }}
          >
            复制邀请
          </Button>
        </>
      )}
      {
        <>
          {invitations.isLoading && <Loading label="正在读取邀请状态" />}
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
          {hasPending && !link && (
            <p>
              有一份邀请正在等待接受。原链接仅在生成时展示；如需再次分享，请生成新邀请，旧链接会失效。
            </p>
          )}
          <Button
            variant="ghost"
            disabled={busy || (!hasPending && !invitations.error)}
            onClick={async () => {
              setBusy(true);
              setMessage("");
              try {
                await invoke("relationships", {
                  action: "revoke-invite",
                  relationshipId: id,
                });
                setGenerated(undefined);
                setMessage("未使用的邀请已撤销");
                await invitations.refetch();
              } catch {
                setMessage("撤销失败，请重试");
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
  const [token] = useState(() => location.hash.slice(1));
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const client = useQueryClient();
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
      <Button
        disabled={busy || !/^[a-f0-9]{64}$/.test(token)}
        onClick={async () => {
          setBusy(true);
          try {
            const result = await invoke<{
              id: string;
            }>("relationships", {
              action: "accept",
              token,
            });
            history.replaceState(null, "", "/join");
            await client.invalidateQueries({ queryKey: ["spaces"] });
            navigate("/spaces/" + result.id);
          } catch (e) {
            setMessage(e instanceof Error ? e.message : "加入失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        {busy ? "正在加入…" : "我愿意加入这个空间"}
      </Button>
      {message && <p role="alert">{message}</p>}
      <Link to="/spaces" className="join-decline">
        暂不参与
      </Link>
    </div>
  );
}
