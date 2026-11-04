import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { invoke } from "../../lib/api";
import { useQueryClient } from "@tanstack/react-query";
import { BrandIllustration } from "../../components/brand/assets";
import { useInvitations } from "./invite-service";
import { Capacitor } from "@capacitor/core";
import { invitationLink } from "../../lib/native-links";
export function Invite({ id }: { id: string }) {
  const [generated, setGenerated] = useState<{
    url: string;
    expiresAt: string;
    spaceId: string;
  }>();
  const invitations = useInvitations(id);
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
  const [, setBusy] = useState(false);
  return (
    <section className="invite-panel form">
      <BrandIllustration name="invitation" />
      <h3>邀请对方加入空间</h3>
      <p>邀请 24 小时内有效，仅可使用一次。创建新邀请会撤销旧链接。</p>
      <Button
        disabled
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
        {"演示模式不能发送邀请"}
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

      {message && <p role="status">{message}</p>}
    </section>
  );
}
export function Join() {
  const [token] = useState(() => location.hash.slice(1));
  const [message, setMessage] = useState("");
  const [, setBusy] = useState(false);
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
        disabled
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
        {"演示模式不能接受真实邀请"}
      </Button>
      {message && <p role="alert">{message}</p>}
      <Link to="/spaces" className="join-decline">
        暂不参与
      </Link>
    </div>
  );
}
