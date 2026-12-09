import { useState, useRef } from "react";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { MangoPeek } from "../../components/brand/dogcat";
import { useSpaces } from "./service";
import { kinds, type Space } from "../../lib/domain";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { FeatureRow, PageHeader } from "../../components/page-primitives";
import { RelationshipCover } from "./relationship-cover";
import { useEmotionCount, useSpaceSummary } from "./summary";
import { useNegotiationAlerts } from "./negotiation-alerts";
export function Spaces() {
  const { spaces, loading, error, create, refresh } = useSpaces();
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [type, setType] = useState<Space["type"]>("friend");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  return (
    <div className="spaces-page">
      <PageHeader
        kicker="RELATIONSHIPS"
        title="关系空间"
        intro="每段关系都有自己的位置，私人内容仍属于你自己。"
      />
      <header className="section-heading">
        <h2>我的关系</h2>
        {!!spaces.length && (
          <Button
            variant="ghost"
            aria-label="新的空间"
            className="create-space-button"
            onClick={() => dialog.current?.showModal()}
          >
            <Icon name="plus" />
            <span>新建空间</span>
          </Button>
        )}
      </header>
      {loading && <Loading label="正在加载你的空间" />}
      {error && (
        <div role="alert" className="empty">
          <p>暂时无法读取空间。</p>
          <Button onClick={() => void refresh()}>重新加载</Button>
        </div>
      )}
      <div
        className={
          "space-collection" + (spaces.length === 1 ? " single-space" : "")
        }
        data-lg-role="focus"
      >
        {spaces.map((space) => (
          <RelationshipCover
            key={space.id}
            space={space}
            variant={spaces.length === 1 ? "featured" : "compact"}
          />
        ))}
      </div>
      {!loading && !error && !spaces.length && (
        <section className="first-space theme-sage">
          <BrandIllustration name="empty-space" />
          <h2>为一段关系留个位置</h2>
          <p>创建空间后，可以先写记录，再邀请对方。</p>
        </section>
      )}
      {!loading && !error && (
        <button
          className="create-space-tile create-space-tile-fused"
          onClick={() => dialog.current?.showModal()}
        >
          <MangoPeek className="tile-mango-peek" />
          <span className="create-plus">
            <Icon name="plus" size={20} weight="bold" />
          </span>
          <span>
            <strong>建立新的关系空间</strong>
            <small>为重要的人留一个位置</small>
          </span>
        </button>
      )}
      <p className="privacy-footnote">
        <Icon name="lock" size={16} />
        每个空间独立，私人记录仅自己可见。
      </p>
      <dialog
        ref={dialog}
        className="native-sheet"
        aria-labelledby="new-space-title"
      >
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await create({ name, type });
              setName("");
              setFailure("");
              dialog.current?.close();
            } catch (e) {
              setFailure(e instanceof Error ? e.message : "创建失败");
            } finally {
              setBusy(false);
            }
          }}
        >
          <div className="row">
            <h2 id="new-space-title">新的关系空间</h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => dialog.current?.close()}
            >
              <Icon name="close" />
            </Button>
          </div>
          <p>记录属于自己；卡片和约定由你们确认。</p>
          <label>
            空间名称
            <input
              autoFocus
              required
              maxLength={40}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="给这个空间起个名字"
            />
          </label>
          <label>
            你们的关系
            <select
              value={type}
              onChange={(e) => setType(e.target.value as Space["type"])}
            >
              {Object.entries(kinds).map(([key, label]) => (
                <option value={key} key={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {failure && <p role="alert">{failure}</p>}
          <Button disabled={busy}>{busy ? "正在创建…" : "创建空间"}</Button>
        </form>
      </dialog>
    </div>
  );
}
export function SpaceHome() {
  const { id = "" } = useParams();
  const { spaces, loading, error } = useSpaces();
  const summary = useSpaceSummary(id);
  const notes = useEmotionCount(id);
  const alerts = useNegotiationAlerts(id);
  const alertCount = alerts.data?.length ?? 0;
  const space = spaces.find((s) => s.id === id);
  if (loading) return <Loading label="正在加载空间" />;
  if (!space || error)
    return (
      <div className="empty" role="alert">
        空间不存在或暂时无法访问。<Link to="/spaces">回到关系空间</Link>
      </div>
    );
  const isCompanion = !!space.is_companion;
  const needsInvite = !isCompanion && summary.data?.members === 1;
  return (
    <div className="space-home">
      <div className="prototype-top">
        <Link className="back" to="/spaces">
          <Icon name="back" size={16} /> 关系空间
        </Link>
      </div>
      <RelationshipCover space={space} detail />
      {needsInvite && (
        <div className="pending-invite">
          <FeatureRow
            to={`/spaces/${id}/invite`}
            icon="custom"
            title="还没有邀请对方"
            description="先发出邀请，对方加入后再一起做决定"
          />
        </div>
      )}
      <div className="section-heading">
        <h2>今天，从这里开始</h2>
      </div>
      <section className="daily-doors" aria-label={isCompanion ? "记录与陪伴" : "记录与协商"}>
        <Link
          className="prototype-feature primary-feature journal-door"
          to={`/spaces/${id}/emotions`}
        >
          <span className="feature-figure">
            <Icon name="waves" size={24} />
          </span>
          <span>
            <strong>
              情绪海
              {notes.data !== undefined && (
                <span className="door-count">{notes.data} 条记录</span>
              )}
            </strong>
            <small>
              {isCompanion ? "写下此刻的心情与感受" : "写下这段关系中的感受"}
            </small>
          </span>
          <Icon name="next" size={16} />
        </Link>
        <Link
          className="prototype-feature decision-door"
          to={isCompanion ? `/spaces/${id}/tasks` : `/spaces/${id}/negotiations`}
        >
          <span className="feature-figure">
            <Icon name={isCompanion ? "tasks" : "discuss"} size={24} />
          </span>
          <span>
            <strong>一起决定</strong>
            <small>
              {isCompanion
                ? summary.data?.open
                  ? `${summary.data.open} 件小约定进行中`
                  : "和 Mango 一起完成的小约定"
                : alertCount > 0
                  ? alerts.data!.some((a) => a.status === "PROPOSAL_PENDING")
                    ? `${alertCount} 项建议等你决定`
                    : alerts.data!.some((a) => a.status === "INVITED")
                      ? `${alertCount} 项协商等你参与`
                      : `${alertCount} 项协商等你的想法`
                  : "一起商量重要的安排"}
            </small>
          </span>
          <Icon name="next" size={16} />
        </Link>
        <Link
          className="prototype-feature secondary-feature send-card-link"
          to={`/spaces/${id}/cards`}
        >
          <span className="feature-figure">
            <Icon name="cards" size={24} />
          </span>
          <span>
            <strong>传达心意</strong>
            <small>
              {summary.data?.received
                ? isCompanion
                  ? summary.data.received === 1
                    ? "Mango 给你留了一张小卡片"
                    : `Mango 给你留了 ${summary.data.received} 张小卡片`
                  : `${summary.data.received} 张卡片等你回应`
                : isCompanion
                  ? "给 Mango 说句心里话，或发个小邀请"
                  : "说句心里话，或发个小邀请"}
            </small>
          </span>
          <Icon name="next" size={16} />
        </Link>
      </section>
      <section className="agreement-overview">
        <header className="section-heading">
          <h2>{isCompanion ? "和 Mango 的约定" : "我们的约定"}</h2>
          <Link to={`/spaces/${id}/tasks`} className="text-action">
            查看全部
            <Icon name="next" size={16} />
          </Link>
        </header>
        {summary.isLoading && <Loading label="正在读取约定" />}
        {summary.error && (
          <p role="alert">
            约定概览暂时不可用。
            <button
              className="text-action"
              onClick={() => void summary.refetch()}
            >
              重试
            </button>
          </p>
        )}
        {!summary.error &&
          !summary.isLoading &&
          (summary.data?.open ? (
            <>
              <p className="agreement-count">
                {summary.data.open} 件还在进行中
              </p>
              <ul>
                {summary.data.upcoming.map((task) => (
                  <li key={task.id}>
                    <Icon name="circle" size={16} />
                    <Link to={`/spaces/${id}/tasks`}>{task.title}</Link>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <div className="agreement-empty">
              <span className="feature-figure">
                <Icon name="scroll" size={24} />
              </span>
              <div>
                <strong>{"还没有待完成的约定"}</strong>
                <p>
                  {isCompanion
                    ? "向 Mango 发出或接受一张小邀请后，会出现在这里。"
                    : "接受一张卡片，或共同确认一个方案后，会出现在这里。"}
                </p>
              </div>
            </div>
          ))}
      </section>
      <div className="section-heading">
        <h2>留给自己的角落</h2>
      </div>
      <FeatureRow
        to={`/spaces/${id}/assistant`}
        icon="agent"
        title={isCompanion ? "和 Mango 聊聊" : "私人助手"}
        description={
          isCompanion
            ? "随时聊聊想法、情绪与日常节奏"
            : "只和你对话，不替你给对方发送内容"
        }
      />
      <div className="space-management-links">
        {needsInvite && (
          <Link className="button outline" to={`/spaces/${id}/invite`}>
            <Icon name="plus" size={16} /> 邀请对方
          </Link>
        )}
        <Link className="button outline" to={`/spaces/${id}/manage`}>
          <Icon name="spaces" size={16} /> 空间管理
        </Link>
      </div>
    </div>
  );
}
