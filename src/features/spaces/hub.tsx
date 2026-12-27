import { useState, useRef } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { AgreementTodoCard } from "../../components/agreement-todo-card";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { FeatureRow } from "../../components/page-primitives";
import {
  CrayonSeaScene,
  CrayonSunMoonScene,
  CrayonCloudStarScene,
  CrayonWindLeafScene,
} from "../../components/brand/crayon-fx";
import { kinds, type Space } from "../../lib/domain";
import { invoke } from "../../lib/api";
import { useApp } from "../../app/provider";
import { sessionGuard } from "../../lib/session-boundary";
import { useSpaces } from "./service";
import { RelationshipCover } from "./relationship-cover";
import { useSpaceHome } from "./summary";
import { useAgreementToggle } from "../cards/agreement";
import { formatShortCodeInput, isValidShortCode } from "./invite";
import { PullToRefresh } from "../../components/pull-to-refresh";

export function Spaces() {
  const { user } = useApp();
  const { spaces, cards, loading, error, companionError, create, refresh } = useSpaces(true);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const joinDialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [type, setType] = useState<Space["type"]>("friend");
  const [busy, setBusy] = useState(false);
  const creating = useRef(false);
  const [failure, setFailure] = useState("");
  const [joinCode, setJoinCode] = useState("");
  const [joinBusy, setJoinBusy] = useState(false);
  const [joinFailure, setJoinFailure] = useState("");

  return (
    <PullToRefresh onRefresh={refresh}>
      <div className="spaces-page">
      <h1>关系空间</h1>
      <p className="d1-poetic-sub">记录属于我们的一切。</p>

      {loading && <Loading label="正在加载你的空间" />}
      {(error || companionError) && (
        <div role="alert" className="empty">
          <p>{error ? "暂时无法读取空间。" : "Mango 陪伴空间暂时无法加载。"}</p>
          <Button onClick={() => void refresh()}>重新加载</Button>
        </div>
      )}

      <div className="space-collection" data-lg-role="focus">
        {spaces.map((space) => (
          <RelationshipCover
            card={cards?.[space.id]}
            loading={loading}
            failed={!!error}
            key={space.id}
            space={space}
            variant={spaces.length === 1 ? "featured" : "compact"}
          />
        ))}
      </div>

      {!loading && !error && !companionError && !spaces.length && (
        <section className="first-space theme-sage">
          <BrandIllustration name="empty-space" />
          <h2>为一段关系留个位置</h2>
          <p>创建空间后，可以先写记录，再邀请对方。</p>
        </section>
      )}

      {!loading && !error && (
        <div className="d1-space-create-group">
          <button
            type="button"
            className="d1-create-space-tile"
            onClick={() => dialog.current?.showModal()}
          >
            <span className="d1-create-space-plus" aria-hidden="true">
              <Icon name="plus" size={20} weight="bold" />
            </span>
            <span>
              <strong>建立新的关系空间</strong>
              <small>为重要的人留一个位置</small>
            </span>
          </button>

          <button
            type="button"
            className="d1-join-space-link"
            onClick={() => {
              setJoinFailure("");
              joinDialog.current?.showModal();
            }}
          >
            <Icon name="custom" size={15} />
            <span>已有 8 位邀请码？点此加入对方的空间</span>
            <Icon name="next" size={14} />
          </button>
        </div>
      )}

      <dialog
        ref={dialog}
        className="native-sheet d1-cal-sheet"
        aria-labelledby="new-space-title"
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
        onClick={(e) => {
          if (!busy && e.target === dialog.current) dialog.current.close();
        }}
      >
        <div className="d1-grabber" />
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (creating.current) return;
            const current = sessionGuard(user);
            creating.current = true;
            setBusy(true);
            setFailure("");
            try {
              await create({ name, type });
              if (!current()) return;
              setName("");
              setFailure("");
              dialog.current?.close();
            } catch (e) {
              if (current()) setFailure(e instanceof Error && !(e instanceof TypeError)
                ? e.message : "网络中断，创建结果还未确认。请用相同名称和关系重试，会先核对上次的结果。");
            } finally {
              creating.current = false;
              setBusy(false);
            }
          }}
        >
          <div className="row">
            <h2 id="new-space-title" className="d1-editorial-title">
              新的关系空间
            </h2>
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
          <label>
            空间名称
            <input
              autoFocus
              required
              maxLength={40}
              disabled={busy}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="给这个空间起个名字"
            />
          </label>
          <label>
            你们的关系
            <select
              disabled={busy}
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
          <Button loading={busy}>创建空间</Button>
        </form>
      </dialog>

      <dialog
        ref={joinDialog}
        className="native-sheet d1-cal-sheet"
        aria-labelledby="join-code-title"
        onCancel={(e) => {
          if (joinBusy) e.preventDefault();
        }}
        onClick={(e) => {
          if (!joinBusy && e.target === joinDialog.current) joinDialog.current.close();
        }}
      >
        <div className="d1-grabber" />
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!isValidShortCode(joinCode) || joinBusy) return;
            const current = sessionGuard(user);
            setJoinBusy(true);
            setJoinFailure("");
            try {
              const result = await invoke<{ id: string }>("relationships", {
                action: "accept",
                code: formatShortCodeInput(joinCode),
              }, user);
              if (!current()) return;
              setJoinCode("");
              joinDialog.current?.close();
              await qc.invalidateQueries({ queryKey: ["spaces", user] });
              if (current()) navigate("/spaces/" + result.id);
            } catch (err) {
              setJoinFailure(err instanceof Error ? err.message : "加入失败，请核对邀请码");
            } finally {
              setJoinBusy(false);
            }
          }}
        >
          <div className="row">
            <h2 id="join-code-title" className="d1-editorial-title">
              凭邀请码加入空间
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => joinDialog.current?.close()}
            >
              <Icon name="close" />
            </Button>
          </div>
          <label className="d1-join-code-field">
            输入对方发来的 8 位邀请码
            <input
              autoFocus
              type="text"
              inputMode="text"
              autoCapitalize="characters"
              autoCorrect="off"
              spellCheck={false}
              maxLength={9}
              placeholder="如 AB2C-9XYZ"
              value={joinCode}
              onChange={(e) => setJoinCode(formatShortCodeInput(e.target.value))}
            />
          </label>
          <p className="d1-join-code-tip">
            加入后可共同交换心意与商量决定；你的私人备忘与情绪记录仍仅自己可见。
          </p>
          {joinFailure && <p role="alert">{joinFailure}</p>}
          <Button disabled={!isValidShortCode(joinCode)} loading={joinBusy}>
            加入这个空间
          </Button>
        </form>
      </dialog>
      </div>
    </PullToRefresh>
  );
}

export function SpaceHome() {
  const { id = "" } = useParams();
  const { spaces, loading, error } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const home = useSpaceHome(id);
  const summary = home.data;
  const openAgreements = summary?.items ?? [];
  const { toggle: toggleAgreement, error: agreementError } = useAgreementToggle(id);

  if (loading) return <Loading variant="page" label="正在加载空间" />;
  if (!space || error || summary === null)
    return (
      <div className="empty" role="alert">
        空间不存在或暂时无法访问。<Link to="/spaces">回到关系空间</Link>
      </div>
    );

  const isCompanion = !!space.is_companion;
  const needsInvite = !isCompanion && !space.pairing_locked && summary?.members === 1;
  const ongoing = summary?.open ?? 0;
  const receivedCount = summary?.received ?? 0;
  const alertCount = isCompanion ? 0 : (summary?.alerts ?? 0);
  const noteCount = summary?.emotionCount ?? 0;

  return (
    <div className="space-home">
      <div className="d1-space-top">
        <Link className="back" to="/spaces">
          <Icon name="back" size={16} /> 关系空间
        </Link>
      </div>

      <RelationshipCover space={space} card={summary} detail />

      {space.pairing_locked && (
        <p className="pending-invite">原有关系已封存。如需邀请新的同伴，请在关系空间首页新建空间。</p>
      )}
      {needsInvite && (
        <div className="pending-invite" style={{ marginBottom: 14 }}>
          <FeatureRow
            to={`/spaces/${id}/invite`}
            icon="custom"
            title="还没有邀请对方"
            description="生成 24 小时一次性链接，邀请对方加入"
          />
        </div>
      )}

      <section aria-label="空间核心功能" style={{ marginTop: 18 }}>
        <div className="section-heading">
          <h2>我们的记录</h2>
        </div>
        <div className="d1-space-doors">
          <div className="d1-space-doors-pair">
            <Link
              className="d1-art-door is-pair tone-blue d1-sky-card d1-ocean-sky-card"
              to={`/spaces/${id}/cards`}
            >
              <CrayonSunMoonScene variant="warm" ambient="sea" />
              <span className="d1-art-door-copy">
                <strong className="d1-art-door-title">传达心意</strong>
              </span>
              <span
                className={`d1-art-door-badge${receivedCount > 0 ? " is-alert" : ""}`}
              >
                {receivedCount > 0 ? `${receivedCount} 张待回应` : "去写一封"}
              </span>
            </Link>

            <Link
              className="d1-art-door is-pair tone-blue d1-sky-card d1-ocean-sky-card"
              to={
                isCompanion
                  ? `/spaces/${id}/tasks`
                  : `/spaces/${id}/negotiations`
              }
            >
              <CrayonCloudStarScene variant="oat" ambient="sea" />
              <span className="d1-art-door-copy">
                <strong className="d1-art-door-title">
                  {isCompanion ? "小约定" : "一起决定"}
                </strong>
              </span>
              <span
                className={`d1-art-door-badge${alertCount > 0 ? " is-alert" : ""}`}
              >
                {isCompanion
                  ? ongoing > 0
                    ? `${ongoing} 件小约定`
                    : "看看约定"
                  : alertCount > 0
                    ? `${alertCount} 项待决定`
                    : "发起商量"}
              </span>
            </Link>
          </div>

          <Link
            className="d1-art-door tone-blue is-wide d1-sea-card"
            to={`/spaces/${id}/emotions`}
          >
            <CrayonSeaScene />
            <span className="d1-art-door-copy">
              <strong className="d1-art-door-title">情绪海</strong>
            </span>
            <span className="d1-art-door-badge">
              {noteCount > 0 ? `${noteCount} 篇心情` : "写下此刻"}
            </span>
          </Link>
        </div>
      </section>

      <section aria-label="我们的约定" style={{ marginBottom: 16 }}>
        <div className="section-heading">
          <h2>{isCompanion ? "和 Mango 的约定" : "我们的约定"}</h2>
          <Link to={`/spaces/${id}/tasks`} className="text-action">
            查看全部 <Icon name="next" size={14} />
          </Link>
        </div>
        {agreementError && <p role="alert">{agreementError}</p>}
        {home.isLoading ? (
          <Loading variant="list" count={2} label="正在读取约定" />
        ) : home.isError ? (
          <p role="alert">约定读取失败，请稍后重试。</p>
        ) : openAgreements.length ? (
          <AgreementTodoCard
            key={id}
            items={openAgreements}
            totalCount={openAgreements.length}
            doneCount={0}
            showHeader={false}
            exitOnComplete
            isCompanion={isCompanion}
            onCommitToggle={toggleAgreement}
          />
        ) : (
          <div className="d1-agreements-card">
            <Link to={`/spaces/${id}/tasks`} className="d1-agreement-empty">
              <span>当前没有进行中的约定，点此查看全部</span>
              <Icon name="next" size={15} />
            </Link>
          </div>
        )}
      </section>

      <Link
        className="d1-fused-card tone-sage is-wide has-night-glow d1-mango-banner has-wind-leaves"
        to={`/spaces/${id}/assistant`}
      >
        <CrayonWindLeafScene />
        <span className="d1-fused-copy">
          <strong className="d1-fused-title" style={{ fontSize: 17 }}>
            和 Mango 聊聊
          </strong>
          <small className="d1-fused-desc">
            {isCompanion
              ? "随时聊聊想法、情绪与日常节奏"
              : "整理此刻的想法，或请狗猫帮你想一句温和的话"}
          </small>
        </span>
      </Link>
    </div>
  );
}
