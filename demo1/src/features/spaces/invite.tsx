import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { BrandIllustration } from "../../components/brand/assets";

export function Invite({ id }: { id: string }) {
  const [link, setLink] = useState("");
  const [message, setMessage] = useState("");

  return (
    <section className="invite-panel form">
      <BrandIllustration name="invitation" />
      <h3 className="d1-editorial-title">邀请对方加入空间</h3>
      <p>邀请 24 小时内有效，仅可使用一次。创建新邀请会自动撤销旧链接。</p>
      <Button
        onClick={() => {
          const code = Math.random().toString(36).slice(2, 10);
          setLink(`${location.origin}/join#${id}-${code}`);
          setMessage("已生成模拟邀请链接，你可以点击下方复制体验。");
        }}
      >
        {link ? "重新生成邀请链接" : "生成 24 小时邀请链接"}
      </Button>
      {link && (
        <>
          <label>
            复制链接并私下发给对方
            <input readOnly value={link} />
          </label>
          <Button
            variant="outline"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(link);
                setMessage("已复制到剪贴板，可发给对方。");
              } catch {
                setMessage("请手动选中上方链接复制。");
              }
            }}
          >
            复制邀请链接
          </Button>
        </>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  );
}

export function Join() {
  const [token] = useState(() => location.hash.slice(1));
  const navigate = useNavigate();

  return (
    <div className="join-panel form join-v18">
      <div className="d1-surface-card" style={{ textAlign: "center" }}>
        <div className="join-visual">
          <BrandIllustration name="invitation" />
        </div>
        <h1 className="d1-editorial-title">
          有一份邀请，
          <br />
          正在等你。
        </h1>
        <p className="join-subtitle">对方想和你共建一个属于彼此的关系空间。</p>
        <div className="join-assurance" style={{ textAlign: "left" }}>
          <strong>一起的事，共同决定。</strong>
          <span>
            加入后可以交换心意、商量安排；你的私人情绪与个人备忘仍只有自己可见。
          </span>
        </div>
        {!token && (
          <p className="tiny-label" style={{ marginBottom: 12 }}>
            原型预览模式：未附带邀请码时，点击下方可直接进入示例空间。
          </p>
        )}
        <Button onClick={() => navigate("/spaces/garden")}>
          接受邀请，进入空间
        </Button>
      </div>
      <Link to="/spaces" className="join-decline">
        暂不参与，返回空间列表
      </Link>
    </div>
  );
}
