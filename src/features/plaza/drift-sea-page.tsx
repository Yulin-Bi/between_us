import { useRef, useState } from "react";
import { useVisibleReceipts } from "./use-visible-receipts";
import { Link, useSearchParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { CrayonDriftSeaScene } from "../../components/brand/crayon-fx";
import { MoodSticker } from "../../components/brand/dogcat";
import {
  BOTTLE_MOODS,
  formatRelativeTime,
  formatRemainingDuration,
  WARM_SEALS,
  pickupKey,
  type BottleMood,
  type WarmSeal,
} from "./data";
import { useApp } from "../../app/provider";
import { usePlaza } from "./service";
import { hapticLight } from "../../lib/native-ux";

export function DriftSeaPage() {
  const [params, setParams] = useSearchParams();
  const initialTab = params.get("tab") === "thrown" ? "thrown" : "picked";

  const [historyTab, setHistoryTab] = useState<"picked" | "thrown">(initialTab);
  const {
    state,
    driftLoading,
    loadingMoreDrift,
    loadMoreDriftHistory,
    error,
    refresh,
    busy,
    now,
    isCoolingDown,
    cooldownRemainingMs,
    hasPendingReply,
    pendingRemainingMs,
    canReleaseActive,
    pickedToday,
    canPickToday,
    canThrow,
    unreadEchoCount,
    historyLoading,
    markEchoesRead,
    throwBottle,
    pickBottle,
    releaseActiveBottle,
    reportActiveBottle,
    replyActiveBottle,
  } = usePlaza({ includePosts: false, history: historyTab });

  // Never copy private text into a new pickup. Derive the visible draft
  // synchronously so a refetch cannot briefly render the previous recipient.
  const { user } = useApp();
  const target = pickupKey(user, state.activeBottle);
  type Draft = { body: string; seal?: WarmSeal };
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const { body: replyDraft, seal: replySeal } = drafts[target] ?? { body: "" };
  const editDraft = (change: Partial<Draft>) => {
    if (!target) return;
    setDrafts((prev) => ({
      ...prev,
      [target]: { ...(prev[target] ?? { body: "" }), ...change },
    }));
  };
  const clearDraft = () => setDrafts((prev) => {
    const next = { ...prev };
    delete next[target];
    return next;
  });
  const [toast, setToast] = useState("");
  const [throwMood, setThrowMood] = useState<BottleMood>("平静");
  const [throwBody, setThrowBody] = useState("");
  const [fishing, setFishing] = useState(false);
  const [calmSeaOpen, setCalmSeaOpen] = useState(
    () => params.get("calm") === "1",
  );

  const throwDialog = useRef<HTMLDialogElement>(null);
  const rulesDialog = useRef<HTMLDialogElement>(null);
  const reportDialog = useRef<HTMLDialogElement>(null);
  const replyCardRef = useRef<HTMLDivElement>(null);

  const historyRef = useRef<HTMLElement>(null);
  const receipts = useVisibleReceipts(
    historyRef, historyTab === "thrown" ? user ?? undefined : undefined,
    state.thrownBottles.filter((b) => b.echoReply?.unread).map((b) => b.id).join(","),
    markEchoesRead,
  );

  const showToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? "" : cur));
    }, 3200);
  };

  const bottleState = isCoolingDown
    ? "cooldown"
    : hasPendingReply
      ? "pending"
      : "idle";

  const statusText = isCoolingDown
    ? `冷静期 · 剩 ${formatRemainingDuration(cooldownRemainingMs)}`
    : hasPendingReply
      ? `待回应 · 剩 ${formatRemainingDuration(pendingRemainingMs)}`
      : canPickToday
        ? "今日可捞 1 次"
        : "今日已捞 · 明天再来";

  const handlePick = async () => {
    if (hasPendingReply) {
      replyCardRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
      return;
    }
    if (!canPickToday) {
      if (isCoolingDown) {
        showToast(
          `冷静期还剩 ${formatRemainingDuration(cooldownRemainingMs)}，期间暂停捞瓶。`,
        );
      } else {
        showToast("今天的捞瓶机会已用完，明天再来海边看看吧。");
      }
      return;
    }
    setFishing(true);
    const res = await pickBottle();
    setFishing(false);
    if (res.ok) {
      hapticLight();
      setCalmSeaOpen(false);
      showToast("捞到了一只漂流瓶，请在 24 小时内送出回音。");
      window.setTimeout(() => {
        replyCardRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }, 80);
    } else if (res.code === "SEA_EMPTY") {
      setCalmSeaOpen(true);
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const handleReplySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const res = await replyActiveBottle({ body: replyDraft, seal: replySeal });
    if (res.ok) {
      clearDraft();
      showToast("你的匿名回音已装回瓶中，顺着海浪漂走啦。");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const handleRelease = async () => {
    if (busy) return;
    const res = await releaseActiveBottle();
    if (res.ok) {
      clearDraft();
      showToast("已将这只瓶子轻轻放回海里，今日捞瓶机会已退还。");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const handleThrowSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const res = await throwBottle({ mood: throwMood, body: throwBody });
    if (res.ok) {
      hapticLight();
      setCalmSeaOpen(false);
      setThrowBody("");
      setThrowMood("平静");
      throwDialog.current?.close();
      setHistoryTab("thrown");
      showToast("匿名漂流瓶已轻轻扔进回声海。");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  return (
    <div className="d1-drift-page">
      <div className="d1-mem-header d1-drift-header">
        <div className="d1-drift-header-top">
          <Link className="back" to="/plaza">
            <Icon name="back" size={17} /> 广场
          </Link>
          <button
            type="button"
            className="d1-drift-rules-trigger"
            onClick={() => rulesDialog.current?.showModal()}
          >
            <Icon name="info" size={14} />
            <span>海边约定</span>
          </button>
        </div>
        <h1>回声海</h1>
      </div>

      {/* 活态蜡笔回声海主舞台 */}
      <section className={`d1-drift-stage is-${bottleState}`}>
        <CrayonDriftSeaScene tall bottleState={bottleState} />

        <div className="d1-drift-stage-top">
          <div className="d1-drift-stage-title">
            <strong>海面此刻有浪</strong>
            <span>把不便开口的情绪匿名装进瓶里</span>
          </div>
          <span
            className={`d1-drift-status-pill is-${bottleState}${!canPickToday && !hasPendingReply && !isCoolingDown ? " is-done" : ""}`}
          >
            {isCoolingDown && <Icon name="hourglass" size={13} />}
            {hasPendingReply && <Icon name="clock" size={13} />}
            {statusText}
          </span>
        </div>

        <div className="d1-drift-stage-actions">
          <button
            type="button"
            className={`d1-drift-sea-btn is-primary${fishing ? " is-fishing" : ""}`}
            disabled={
              busy ||
              isCoolingDown ||
              (!canPickToday && !hasPendingReply) ||
              fishing
            }
            onClick={() => void handlePick()}
          >
            <Icon name="waves" size={16} />
            <span>
              {fishing
                ? "正在捞起…"
                : hasPendingReply
                  ? "回应这只瓶子"
                  : isCoolingDown
                    ? "暂停捞瓶"
                    : pickedToday
                      ? "今日已捞过"
                      : "捞一只瓶子"}
            </span>
          </button>

          <button
            type="button"
            className="d1-drift-sea-btn"
            disabled={!canThrow}
            onClick={() => throwDialog.current?.showModal()}
          >
            <Icon name="anonymous" size={16} />
            <span>{canThrow ? "匿名扔瓶子" : "暂停扔瓶"}</span>
          </button>
        </div>
      </section>

      {toast && (
        <p className="d1-drift-toast" role="status">
          {toast}
        </p>
      )}

      {error && (
        <p className="error" role="alert">
          {error.message}{" "}
          <button type="button" className="text-action" onClick={refresh}>
            重试
          </button>
        </p>
      )}

      {driftLoading && <Loading variant="spinner" label="正在听海潮声" />}

      {/* 3 天冷静期提示卡 */}
      {isCoolingDown && (
        <section className="d1-drift-cooldown-card" role="status">
          <div className="d1-drift-cooldown-head">
            <span className="d1-drift-cooldown-icon">
              <Icon name="hourglass" size={18} />
            </span>
            <div>
              <strong>海边冷静期进行中</strong>
              <p>
                上一只漂流瓶未在 24 小时内给出回应，未来{" "}
                <b>{formatRemainingDuration(cooldownRemainingMs)}</b>{" "}
                内暂停捞瓶与扔瓶。
              </p>
            </div>
          </div>
        </section>
      )}

      {/* 冷海面温柔兜底明信片（诚实署名为狗猫，绝不伪装陌生人） */}
      {calmSeaOpen && !hasPendingReply && !isCoolingDown && (
        <section className="d1-drift-calm-card" role="status">
          <div className="d1-drift-calm-top">
            <div className="d1-drift-calm-lead">
              <span className="d1-drift-calm-sticker" aria-hidden="true">
                <MoodSticker mood="平静" decorative />
              </span>
              <div className="d1-drift-calm-copy">
                <span className="d1-drift-calm-badge">狗猫 · 海边留声</span>
                <strong>此刻海面很安静</strong>
              </div>
            </div>
            <button
              type="button"
              className="d1-drift-calm-close"
              aria-label="收起海边明信片"
              onClick={() => setCalmSeaOpen(false)}
            >
              <Icon name="close" size={14} />
            </button>
          </div>
          <p className="d1-drift-calm-desc">
            暂时还没有其他旅人漂来的瓶子，今日捞瓶机会未消耗。你可以稍后再来听潮，或先匿名扔下一只。
          </p>
          <div className="d1-drift-calm-actions">
            {canThrow && (
              <Button
                type="button"
                className="d1-drift-calm-primary"
                onClick={() => {
                  setCalmSeaOpen(false);
                  throwDialog.current?.showModal();
                }}
              >
                <Icon name="anonymous" size={15} />
                <span>先扔一只漂流瓶</span>
              </Button>
            )}
            <button
              type="button"
              className="d1-drift-calm-dismiss"
              onClick={() => setCalmSeaOpen(false)}
            >
              知道了
            </button>
          </div>
        </section>
      )}

      {/* 当前已捞起、等待 24h 内回应的匿名漂流瓶 */}
      {hasPendingReply && state.activeBottle && (
        <section key={target} ref={replyCardRef} className="d1-drift-active-card">
          <div className="d1-drift-active-head">
            <span className="d1-drift-anon-badge">
              <Icon name="anonymous" size={13} />
              {state.activeBottle.alias}
            </span>
            <div className="d1-drift-active-head-right">
              <span className="d1-drift-countdown">
                <Icon name="clock" size={13} />
                剩 {formatRemainingDuration(pendingRemainingMs)}
              </span>
              <button
                type="button"
                className="d1-plaza-more-btn"
                aria-label="更多操作"
                onClick={() => reportDialog.current?.showModal()}
              >
                <Icon name="more" size={18} weight="bold" />
              </button>
            </div>
          </div>

          <div className="d1-drift-bottle-main">
            <div className="d1-drift-bottle-copy">
              <p className="d1-drift-bottle-body">{state.activeBottle.body}</p>
              <time className="d1-drift-bottle-time">
                {formatRelativeTime(state.activeBottle.createdAt, now)}投海
              </time>
            </div>
            <span className="d1-drift-mood-stamp" aria-hidden="true">
              <MoodSticker
                mood={state.activeBottle.mood}
                decorative
              />
            </span>
          </div>

          {/* 暖心轻回应贴印 */}
          <div
            className="d1-drift-seal-row"
            role="group"
            aria-label="附带一份暖心贴印"
          >
            {WARM_SEALS.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`d1-drift-seal-chip${replySeal === s.id ? " is-active" : ""}`}
                disabled={busy}
                aria-pressed={replySeal === s.id}
                onClick={() =>
                  editDraft({ seal: replySeal === s.id ? undefined : s.id })
                }
              >
                <Icon
                  name={
                    s.id === "送片星光"
                      ? "agent"
                      : s.id === "抱抱你"
                        ? "hug"
                        : "wave"
                  }
                  size={14}
                />
                <span>{s.label}</span>
              </button>
            ))}
          </div>

          <form
            className="d1-drift-reply-form"
            onSubmit={(e) => void handleReplySubmit(e)}
          >
            <textarea
              rows={3}
              maxLength={240}
              value={replyDraft}
              disabled={busy}
              onChange={(e) => editDraft({ body: e.target.value })}
              placeholder="写一句真诚、温和的匿名回音，送回海里…"
              aria-label="回应漂流瓶"
            />
            <div className="d1-drift-reply-foot">
              {canReleaseActive ? (
                <button
                  type="button"
                  className="d1-drift-release-btn"
                  disabled={busy}
                  onClick={() => void handleRelease()}
                >
                  轻轻放回海里
                </button>
              ) : (
                <span>{replyDraft.length}/240 · 匿名发送</span>
              )}
              <Button
                type="submit"
                className="d1-drift-reply-send"
                disabled={!replyDraft.trim() && !replySeal}
                loading={busy}
              >
                送出回音
              </Button>
            </div>
          </form>
        </section>
      )}

      {/* 漂流记录：我捞到的 / 我扔出的 */}
      <section ref={historyRef} className="d1-drift-history">
        <div className="d1-drift-history-head">
          <div className="segmented" role="tablist" aria-label="漂流记录筛选">
            <button
              type="button"
              role="tab"
              aria-pressed={historyTab === "picked"}
              aria-selected={historyTab === "picked"}
              onClick={() => {
                setHistoryTab("picked");
                setParams({}, { replace: true });
              }}
            >
              我捞到的
            </button>
            <button
              type="button"
              role="tab"
              aria-pressed={historyTab === "thrown"}
              aria-selected={historyTab === "thrown"}
              onClick={() => {
                setHistoryTab("thrown");
                setParams({ tab: "thrown" }, { replace: true });
              }}
            >
              我扔出的
              {unreadEchoCount > 0 && (
                <i className="d1-drift-tab-dot" aria-label="有新回音" />
              )}
            </button>
          </div>
        </div>

        {receipts.failed && (
          <p role="alert">
            回音已读状态同步失败，提醒已保留。
            <button className="text-action" type="button" onClick={() => void receipts.retry()}>重试</button>
          </p>
        )}
        {historyLoading ? <Loading variant="list" count={3} label="正在读取漂流记录" /> : historyTab === "picked" ? (
          state.pickedHistory.length === 0 ? (
            <p className="d1-plaza-empty">
              还没有捞过漂流瓶，今天可以先捞一只听听远方的心声。
            </p>
          ) : (
            <div className="d1-drift-log-list">
              {state.pickedHistory.map((b) => (
                <article
                  key={b.id}
                  className={`d1-drift-log-card is-${b.status}`}
                >
                  <div className="d1-drift-log-meta">
                    <time>{formatRelativeTime(b.createdAt, now)}投海</time>
                    <span className={`d1-drift-log-tag is-${b.status}`}>
                      {b.status === "replied" ? "已回应" : "超时未回"}
                    </span>
                  </div>
                  <div className="d1-drift-log-main">
                    <p className="d1-drift-log-body">{b.body}</p>
                    <span
                      className="d1-drift-mood-stamp is-sm"
                      aria-hidden="true"
                    >
                      <MoodSticker
                        mood={b.mood}
                        decorative
                      />
                    </span>
                  </div>
                  {(b.replyBody || b.replySeal) && (
                    <div className="d1-drift-log-echo">
                      <div className="d1-drift-echo-head">
                        <span>我的匿名回音</span>
                        {b.replySeal && (
                          <em className="d1-drift-echo-seal">{b.replySeal}</em>
                        )}
                      </div>
                      {b.replyBody && <p>{b.replyBody}</p>}
                    </div>
                  )}
                </article>
              ))}
              {state.pickedHasMore && (
                <div className="d1-list-load-more">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={loadingMoreDrift}
                    onClick={() => void loadMoreDriftHistory()}
                  >
                    {loadingMoreDrift ? "正在加载…" : "加载更多记录"}
                  </Button>
                </div>
              )}
            </div>
          )
        ) : state.thrownBottles.length === 0 ? (
          <p className="d1-plaza-empty">
            你还没有向回声海扔过漂流瓶，随时可以匿名写下此刻的感受。
          </p>
        ) : (
          <div className="d1-drift-log-list">
            {state.thrownBottles.map((b) => (
              <article key={b.id} className="d1-drift-log-card">
                <div className="d1-drift-log-meta">
                  <time>{formatRelativeTime(b.createdAt, now)}扔出</time>
                  <span className="d1-drift-log-tag">
                    {b.echoReply ? "已收回音" : "漂流中"}
                  </span>
                </div>
                <div className="d1-drift-log-main">
                  <p className="d1-drift-log-body">{b.body}</p>
                  <span
                    className="d1-drift-mood-stamp is-sm"
                    aria-hidden="true"
                  >
                    <MoodSticker
                      mood={b.mood}
                      decorative
                    />
                  </span>
                </div>
                {b.echoReply ? (
                  <div className="d1-drift-log-echo">
                    <div className="d1-drift-echo-head">
                      <span>{b.echoReply.alias}的回音</span>
                      {b.echoReply.seal && (
                        <em className="d1-drift-echo-seal">
                          {b.echoReply.seal}
                        </em>
                      )}
                    </div>
                    <p data-receipt={b.echoReply.unread ? b.id : undefined}>{b.echoReply.body}</p>
                  </div>
                ) : (
                  <p className="d1-drift-floating-hint">
                    正在回声海里漂流，等待有缘人捞起…
                  </p>
                )}
              </article>
            ))}
            {state.thrownHasMore && (
              <div className="d1-list-load-more">
                <Button
                  type="button"
                  variant="ghost"
                  disabled={loadingMoreDrift}
                  onClick={() => void loadMoreDriftHistory()}
                >
                  {loadingMoreDrift ? "正在加载…" : "加载更多记录"}
                </Button>
              </div>
            )}
          </div>
        )}
      </section>

      {/* 海边约定弹窗 */}
      <dialog
        ref={rulesDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="sea-rules-title"
      >
        <div className="d1-grabber" />
        <div className="d1-plaza-sheet-form">
          <div className="d1-plaza-sheet-head">
            <h2 id="sea-rules-title" className="d1-editorial-title">
              海边约定
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => rulesDialog.current?.close()}
            >
              <Icon name="close" size={18} />
            </Button>
          </div>

          <div className="d1-drift-rule-cards">
            <div className="d1-drift-rule-item">
              <span className="d1-drift-rule-icon">
                <Icon name="anonymous" size={18} />
              </span>
              <div>
                <strong>全程匿名漂流</strong>
                <p>扔瓶与回音都不会展示你的昵称和头像，只留下此刻的心情。</p>
              </div>
            </div>

            <div className="d1-drift-rule-item">
              <span className="d1-drift-rule-icon">
                <Icon name="waves" size={18} />
              </span>
              <div>
                <strong>每天一次海上相遇</strong>
                <p>
                  每天可以捞起 1 只未知漂流瓶；若 5
                  分钟内不知如何接话，可轻轻放回海里不计惩罚。
                </p>
              </div>
            </div>

            <div className="d1-drift-rule-item">
              <span className="d1-drift-rule-icon">
                <Icon name="clock" size={18} />
              </span>
              <div>
                <strong>24 小时回音约定</strong>
                <p>
                  收下瓶子后请在 24 小时内给出回应；若超时未回，未来 3
                  天内将暂停捞瓶与扔瓶。
                </p>
              </div>
            </div>
          </div>

          <Button
            type="button"
            className="d1-plaza-submit-btn"
            onClick={() => rulesDialog.current?.close()}
          >
            知道了
          </Button>
        </div>
      </dialog>

      {/* 漂流瓶安全举报弹窗 */}
      <dialog
        key={"report-" + target}
        ref={reportDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="bottle-report-title"
      >
        <div className="d1-grabber" />
        <div className="d1-plaza-sheet-form">
          <div className="d1-plaza-sheet-head">
            <h2 id="bottle-report-title" className="d1-editorial-title">
              保护海边的安静
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => reportDialog.current?.close()}
            >
              <Icon name="close" size={18} />
            </Button>
          </div>
          <p className="d1-plaza-report-desc">
            如果这只漂流瓶包含冒犯、广告或令你不适的内容，你可以直接举报并移出，不会触发冷静期。
          </p>
          <div className="d1-plaza-report-actions">
            <button
              type="button"
              className="d1-plaza-report-btn is-danger"
              disabled={busy}
              onClick={async () => {
                const dialog = reportDialog.current;
                const res = await reportActiveBottle();
                dialog?.close();
                if (res.ok) clearDraft();
                showToast(
                  res.ok
                    ? "已举报并移出该漂流瓶，感谢你守护回声海的安静。"
                    : (res.error ?? "处理失败"),
                );
              }}
            >
              <Icon name="flag" size={16} />
              <span>举报并移出这只瓶子</span>
            </button>
            <Button
              type="button"
              variant="outline"
              className="d1-plaza-submit-btn"
              onClick={() => reportDialog.current?.close()}
            >
              取消
            </Button>
          </div>
        </div>
      </dialog>

      {/* 匿名扔漂流瓶弹窗 */}
      <dialog
        ref={throwDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="throw-bottle-title"
      >
        <div className="d1-grabber" />
        <form
          className="d1-plaza-sheet-form"
          onSubmit={(e) => void handleThrowSubmit(e)}
        >
          <div className="d1-plaza-sheet-head">
            <h2 id="throw-bottle-title" className="d1-editorial-title">
              匿名扔一只漂流瓶
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => throwDialog.current?.close()}
            >
              <Icon name="close" size={18} />
            </Button>
          </div>

          <div
            className="d1-bottle-mood-strip"
            role="radiogroup"
            aria-label="选择此刻心情表情"
          >
            {BOTTLE_MOODS.map((m) => (
              <button
                key={m}
                type="button"
                className={`d1-bottle-mood-btn${throwMood === m ? " is-active" : ""}`}
                aria-label={m}
                aria-pressed={throwMood === m}
                onClick={() => setThrowMood(m)}
              >
                <MoodSticker mood={m} decorative />
                <span>{m}</span>
              </button>
            ))}
          </div>

          <div className="d1-plaza-paper-box">
            <textarea
              rows={4}
              maxLength={280}
              required
              value={throwBody}
              onChange={(e) => setThrowBody(e.target.value)}
              placeholder="匿名写下此刻想安放的情绪，海浪会把它带给远方的陌生人…"
              aria-label="漂流瓶内容"
            />
            <div className="d1-plaza-paper-foot">
              <span className="d1-plaza-anon-note">
                <Icon name="anonymous" size={14} /> 全程匿名，不展示昵称与头像
              </span>
              <span className="d1-plaza-char-count">{throwBody.length}/280</span>
            </div>
          </div>

          <Button
            type="submit"
            className="d1-plaza-submit-btn"
            disabled={!throwBody.trim() || !canThrow}
            loading={busy}
          >
            封口扔进海里
          </Button>
        </form>
      </dialog>
    </div>
  );
}
