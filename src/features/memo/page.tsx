import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { FeatureRow } from "../../components/prototype";
import { useApp } from "../../app/provider";
import { usePersonalItems } from "./service";
import { useAIPermissions } from "../insights/service";
import { useConfirm } from "../../components/confirmation";
export function PersonalHub() {
  const confirm=useConfirm();
  const { user } = useApp();
  const welcomeKey = `zhijian-welcome-suggestion-${user ?? 'demo'}`;
  const [welcomeVisible, setWelcomeVisible] = useState(() => {
    try { return localStorage.getItem(welcomeKey) !== "hidden"; }
    catch { return true; }
  });
  const hideWelcome = () => {
    try { localStorage.setItem(welcomeKey, "hidden"); } catch { /* demo remains usable */ }
    setWelcomeVisible(false);
  };
  const [welcomeBusy, setWelcomeBusy] = useState(false);
  const [welcomeError, setWelcomeError] = useState("");
  const [params, setParams] = useSearchParams();
  const selected = params.get("filter");
  const filter = selected === "memo" || selected === "all" ? selected : "todo";
  const query = usePersonalItems(filter);
  // 待办里已完成排最后。
  const sortedItems = [...query.items].sort((a, b) => {
    if (a.kind === "todo" && b.kind === "todo") {
      if (a.completed_at && !b.completed_at) return 1;
      if (!a.completed_at && b.completed_at) return -1;
    }
    return 0;
  });
  const permissions = useAIPermissions();
  const analysis =
    permissions.data?.find((item) => item.scope === "memo")?.enabled ?? false;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <div className="personal-hub">
      <small className="page-kicker">PERSONAL · PRIVATE</small>
      <h1>个人备忘</h1>
      <p className="page-intro">
        {analysis
          ? "记录事实、随记和待办 · 狗猫分析已在「我的」全局开启。"
          : "记录事实、随记和待办 · 狗猫默认不分析。"}
      </p>
      <p className="privacy-footnote">
        <Icon name="lock" size={16} />
        仅自己可见 · 狗猫分析在「我的」中统一设置
      </p>
      {welcomeVisible && (
        <section className="dogcat-welcome-suggestion" aria-label="来自狗猫的欢迎卡片">
          <div className="dogcat-welcome-source">
            <Icon name="agent" size={16} /> 来自狗猫
            
          </div>
          <div className="dogcat-welcome-inner">
            <div className="dogcat-welcome-copy">
              <h2>欢迎来到狗猫的知间APP</h2>
              <p>希望你在这里收获温暖和成长。</p>
            </div>
            <img src="/assets/dogcat/dogcat-v15/moods/dogcat-happy.webp" width={88} height={88} alt="" />
          </div>
          <div className="dogcat-welcome-actions">
            <Button
              disabled={welcomeBusy}
              onClick={async () => {
                setWelcomeBusy(true);
                setWelcomeError("");
                try {
                  await query.save({
                    kind: "todo",
                    content: "欢迎来到狗猫的知间APP，希望你在这里收获温暖和成长。",
                    due_at: null,
                    completed_at: null,
                  }, crypto.randomUUID(), false);
                  hideWelcome();
                } catch {
                  setWelcomeError("加入待办失败，请稍后重试。");
                } finally { setWelcomeBusy(false); }
              }}
            >
              <Icon name="plus" size={16} /> {welcomeBusy ? "正在加入…" : "加入待办"}
            </Button>
            <Button variant="outline" disabled={welcomeBusy} onClick={hideWelcome}>暂不需要</Button>
          </div>
          {welcomeError && <p role="alert">{welcomeError}</p>}
        </section>
      )}
      <div className="section-heading">
        <h2>我的记录</h2>
        <Button asChild>
          <Link
            aria-label="新增"
            to={"/memo/new?kind=" + (filter === "memo" ? "memo" : "todo")}
          >
            <Icon name="plus" size={17} />
            新建
          </Link>
        </Button>
      </div>
      <div className="segmented" aria-label="筛选个人记录">
        {(
          [
            ["todo", "待办"],
            ["memo", "随记"],
            ["all", "全部"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            aria-pressed={filter === key}
            onClick={() => setParams({ filter: key })}
          >
            {label}
          </button>
        ))}
      </div>
      {query.isLoading && <Loading label="正在读取个人记录" />}
      {query.error && (
        <p role="alert">
          {query.error.message}
          <button className="text-action" onClick={() => void query.refetch()}>
            重新加载
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {!query.isLoading && !query.error && !query.items.length && (
        <div className="journal-empty">
          <BrandIllustration name="empty-notes" />
          <h2>这里还是空的</h2>
          <p>记录还没开始，点右上角「＋新建」即可。</p>
        </div>
      )}
      {!!sortedItems.length && (
        <div className="personal-list">
          {sortedItems.map((item) => (
            <article className="personal-record" key={item.id}>
              <div className="personal-record-main">
                {item.kind === "todo" ? (
                  <input
                    type="checkbox"
                    aria-label={`完成待办：${item.content}`}
                    checked={!!item.completed_at}
                    disabled={busy}
                    onChange={async () => {
                      setBusy(true);
                      try {
                        await query.save(
                          {
                            ...item,
                            completed_at: item.completed_at
                              ? null
                              : new Date().toISOString(),
                          },
                          item.id,
                          true,
                        );
                      } catch {
                        setError("更新失败，请重试");
                      } finally {
                        setBusy(false);
                      }
                    }}
                  />
                ) : (
                  <Icon name="notes" />
                )}
                <div className="personal-record-body">
                  <p className={item.completed_at ? "is-complete" : ""}>
                    {item.content}
                  </p>
                  <small>
                    {item.kind === "todo" ? "待办" : "随记"}
                    {item.due_at
                      ? " · " + new Date(item.due_at).toLocaleDateString("zh-CN")
                      : ""}
                    {item.completed_at ? " · 已完成" : ""}
                  </small>
                </div>
              </div>
              <div className="personal-record-actions">
                <Link
                  aria-label="编辑"
                  className="personal-icon-btn"
                  to={"/memo/edit/" + item.id}
                >
                  <Icon name="pencil" size={17} />
                </Link>
                <button
                  type="button"
                  aria-label="删除"
                  className="personal-icon-btn"
                  disabled={busy}
                  onClick={async () => {
                    if (!await confirm("删除后无法恢复。","删除这条个人记录？")) return;
                    setBusy(true);
                    try {
                      await query.remove(item.id);
                    } catch {
                      setError("删除失败，请重试");
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <Icon name="trash" size={17} />
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
      {query.hasNextPage && (
        <Button
          variant="outline"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          加载更多
        </Button>
      )}
      <FeatureRow
        to="/settings/reviews/memo"
        icon="notes"
        title="最近生活"
        description="回看自己留下的生活记录"
      />
    </div>
  );
}
