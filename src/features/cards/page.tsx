import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { MoodSticker } from "../../components/brand/dogcat";
import {
  CrayonHeartLetterScene,
  CrayonInviteScene,
} from "../../components/brand/crayon-fx";
import { Postcard, splitInviteMeta, formatWhen } from "./postcard";
import { CardReply, CardReplyAction } from "./thread";
import {
  useCardActiveDays,
  useCards,
  useMemberNames,
  useWishReplies,
} from "./service";
import { useSpaces } from "../spaces/service";
import { useProfile } from "../auth/profile";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import {
  CalendarSheet,
  DatePickerField,
} from "../../components/calendar-picker";
import { dayKey } from "../reviews/dates";
import { friendlyDateLabel, groupByDate } from "../../lib/date-groups";
import { PullToRefresh } from "../../components/pull-to-refresh";

const statusNames = (
  status: string,
  mine: boolean,
  kind: string = "invitation",
) => {
  if (kind === "message") {
    return { sent: "已送达", withdrawn: "已撤回" }[status] ?? "已送达";
  }
  if (status === "accepted") return "已成约定";
  return (
    {
      sent: mine ? "等待对方" : "待你回应",
      revise: mine ? "对方希望调整" : "已提调整",
      declined: "已婉拒",
      withdrawn: "已撤回",
    }[status] ?? ""
  );
};

function TimePicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <DatePickerField
      value={value}
      ariaLabel="选择约定日期"
      placeholder="从日历选择日期"
      onChange={onChange}
    />
  );
}

function ReviseSuggestion({
  cardId,
  recipientId,
  round,
  updatedAt,
}: {
  cardId: string;
  recipientId: string;
  round?: string | null;
  updatedAt?: string;
}) {
  const replies = useWishReplies(cardId, { recipientId, round, updatedAt });
  const suggestion = replies.data?.[0];
  if (!suggestion) return null;
  const parts: string[] = [];
  for (const line of suggestion.content.split("\n")) {
    if (line.startsWith("时间："))
      parts.push(`时间为${formatWhen(line.slice(3))}`);
    else if (line.startsWith("地点：")) parts.push(`地点为${line.slice(3)}`);
    else if (line.trim()) parts.push(line.trim());
  }
  return (
    <div className="wish-reply-display">
      <p>对方建议{parts.join("，")}</p>
    </div>
  );
}

export function Cards() {
  const confirm = useConfirm();
  const { id = "" } = useParams();
  const {
    spaces,
    loading: spacesLoading,
    error: spaceError,
    refresh: refreshSpaces,
  } = useSpaces();
  const space = spaces.find((item) => item.id === id);
  const isCompanion = !!space?.is_companion;
  const backLabel = space?.name ?? "回到空间";
  const [params, setParams] = useSearchParams();
  const filter =
    params.get("filter") === "sent"
      ? "sent"
      : params.get("filter") === "all"
        ? "all"
        : "received";
  const setFilter = (value: string) => setParams({ filter: value });
  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const today = dayKey(new Date());
  const [calMonth, setCalMonth] = useState(() => today.slice(0, 7));
  const [calOpen, setCalOpen] = useState(false);

  const {
    cards,
    waitingCount,
    user,
    action,
    loading,
    error,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    refresh,
  } = useCards(id, filter, selectedDate);
  const cardActiveDays = useCardActiveDays(id, filter, calMonth, calOpen);
  const names = useMemberNames(id).data;
  const myProfile = useProfile().data;

  const [replyCard, setReplyCard] = useState<string | null>(null);
  const [opened, setOpened] = useState<{ id: string; revision: number } | null>(
    null,
  );
  const detailCardId = opened?.id;
  const [reviseCard, setReviseCard] = useState<string | null>(null);
  const [reviseWhen, setReviseWhen] = useState("");
  const [reviseWhere, setReviseWhere] = useState("");
  const [reproposeCard, setReproposeCard] = useState<string | null>(null);
  const [reproposeContent, setReproposeContent] = useState("");
  const [reproposeWhen, setReproposeWhen] = useState("");
  const [reproposeWhere, setReproposeWhere] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");

  const signerOf = (c: { sender_id: string }) =>
    (c.sender_id === user ? myProfile?.nickname : names?.[c.sender_id]) ||
    (isCompanion && c.sender_id !== user ? "Mango" : "知间朋友");

  useEffect(() => {
    if (!calOpen && !detailCardId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setCalOpen(false);
        setOpened(null);
        setReviseCard(null);
        setReproposeCard(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [calOpen, detailCardId]);

  const closeDetailModal = () => {
    setOpened(null);
    setReviseCard(null);
    setReproposeCard(null);
    setReviseWhen("");
    setReviseWhere("");
    setReproposeContent("");
    setReproposeWhen("");
    setReproposeWhere("");
  };

  const detailCard = detailCardId
    ? (cards.find((x) => x.id === detailCardId) ?? null)
    : null;
  const changed =
    opened && detailCard && detailCard.revision !== opened.revision;
  const visible = cards;
  const cardGroups = groupByDate(visible);
  const waiting = waitingCount ?? 0;

  const act = async (
    cardId: string,
    name: "reply" | "withdraw" | "respond" | "repropose" | "delete",
    decision?: string,
    content?: string,
  ) => {
    const card = cards.find((c) => c.id === cardId);
    if (!card || (opened?.id === cardId && card.revision !== opened.revision)) {
      setFailure("邀请内容已更新，请重新查看后操作。");
      return;
    }
    if (
      name === "withdraw" &&
      !(await confirm(
        card?.kind === "message"
          ? "撤回后，这句心里话和回复将从双方列表中移除，无法恢复。"
          : "撤回后，对方不能再接受这张邀请。",
        card?.kind === "message" ? "撤回心里话？" : "撤回邀请？",
      ))
    )
      return;
    if (
      name === "delete" &&
      !(await confirm(
        "删除这张已撤回的心里话及其回复，双方列表都会移除，无法恢复。",
        "删除心里话？",
      ))
    )
      return;
    setBusy(true);
    setFailure("");
    try {
      await action(cardId, card.revision, name, decision, content);
    } catch (e) {
      setFailure(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const openCalendar = () => {
    setCalMonth((selectedDate ?? today).slice(0, 7));
    setCalOpen(true);
  };

  const calendarModal =
    calOpen && typeof document !== "undefined"
      ? createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setCalOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label="按日期筛选心意卡"
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      setSelectedDate(today);
                      setCalOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {selectedDate && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        setSelectedDate(undefined);
                        setCalOpen(false);
                      }}
                    >
                      查看全部
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setCalOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              {cardActiveDays.error && (
                <p role="alert">
                  心意卡日期读取失败。
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => void cardActiveDays.refetch()}
                  >
                    重试
                  </button>
                </p>
              )}
              <CalendarSheet
                month={calMonth}
                selected={selectedDate}
                today={today}
                loading={cardActiveDays.isFetching}
                activeDays={cardActiveDays.isFetching || cardActiveDays.error ? undefined : cardActiveDays.data}
                onMonthChange={setCalMonth}
                onSelect={(day) => {
                  setSelectedDate(day);
                  setCalOpen(false);
                }}
                legend={
                  <div className="calendar-legend">
                    <span>
                      <i className="dot-record" />
                      有心意卡的日期
                    </span>
                  </div>
                }
              />
            </div>
          </div>,
          document.body,
        )
      : null;

  if (!space) {
    if (spacesLoading) return <Loading label="正在加载空间" />;
    return (
      <div className="empty" role="alert">
        空间不存在或暂时无法访问。<Link to="/spaces">回到关系空间</Link>
        {spaceError && (
          <Button onClick={() => void refreshSpaces()}>重试</Button>
        )}
      </div>
    );
  }
  return (
    <PullToRefresh onRefresh={refresh}>
      <div className="cards-page">
        <div className="prototype-top">
          <Link className="back" to={"/spaces/" + id}>
            <Icon name="back" size={17} /> {backLabel}
          </Link>
        </div>
        <h1 className="d1-agreements-title">传达心意</h1>

        <CardChoices id={id} />

        {!!waiting && (
          <p className="inbox-pulse">
            <Icon name="cards" size={17} />
            {waiting} 张邀请等你回应
          </p>
        )}

        <div className="section-heading">
          <h2>往来的心意</h2>
          <small>
            {hasNextPage
              ? `已加载 ${visible.length} 张`
              : `${visible.length} 张卡片`}
          </small>
        </div>
        <div className="d1-memo-toolbar">
          <div className="segmented" aria-label="筛选意愿卡">
            {[
              ["received", "收到"],
              ["sent", "发出"],
              ["all", "全部"],
            ].map(([key, label]) => (
              <button
                key={key}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="d1-memo-tool-actions">
            <button
              type="button"
              className={`d1-icon-circle${selectedDate ? " is-active" : ""}`}
              aria-label="选择日期"
              title="选择日期"
              onClick={openCalendar}
            >
              <Icon name="calendar" size={20} weight="regular" />
            </button>
          </div>
        </div>

        {selectedDate && (
          <div className="d1-active-date-pill">
            <Icon name="calendar" size={14} />
            <span>{friendlyDateLabel(selectedDate)}</span>
            <button
              type="button"
              aria-label="清除日期筛选"
              onClick={() => setSelectedDate(undefined)}
            >
              ×
            </button>
          </div>
        )}
        {calendarModal}

        {loading && <Loading label="正在读取意愿卡" />}
        {error && (
          <p role="alert">
            意愿卡暂时无法加载。
            <button className="text-action" onClick={() => void refresh()}>
              重新加载
            </button>
          </p>
        )}
        {failure && <p role="alert">{failure}</p>}

        {!loading && !error && !visible.length && (
          <div className="empty">
            <BrandIllustration name="wish-card" />
            <h3>
              {selectedDate
                ? `${friendlyDateLabel(selectedDate)}没有心意卡`
                : filter === "received"
                  ? "还没有收到卡片"
                  : filter === "sent"
                    ? "还没有发出卡片"
                    : "这里还没有心意卡"}
            </h3>
            <p>
              {selectedDate
                ? "可以切换其他有小圆点的日期，或查看全部。"
                : isCompanion
                  ? "给 Mango 说句心里话，或约一件放松的小事。"
                  : "说句心里话，或邀请对方一起做件小事。"}
            </p>
          </div>
        )}

        <div className="d1-heart-list">
          {cardGroups.map((group) => (
            <section className="date-group-section" key={group.key}>
              <div className="date-group-heading">
                <span>{group.label}</span>
              </div>
              <div className="d1-heart-group-items">
                {group.items.map((c) => {
                  const isMine = c.sender_id === user;
                  const isMsg = c.kind === "message";
                  const meta = isMsg
                    ? { text: c.public_content, when: "", where: "" }
                    : splitInviteMeta(c.public_content);
                  const waitingMe = !isMsg && c.status === "sent" && !isMine;
                  const statusLabel = statusNames(c.status, isMine, c.kind);
                  return (
                    <article
                      className={`d1-heart-card ${isMsg ? "is-message" : "is-invite"} is-tappable`}
                      key={c.id}
                      role="button"
                      tabIndex={0}
                      aria-label={`查看${isMine ? "我发出的" : signerOf(c) + "发来的"}${isMsg ? "心里话" : "小邀请"}详情`}
                      onClick={() => {
                        setReplyCard(null);
                        setOpened({ id: c.id, revision: c.revision });
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setReplyCard(null);
                          setOpened({ id: c.id, revision: c.revision });
                        }
                      }}
                    >
                      <header className="d1-heart-head">
                        <span className="d1-heart-from">
                          <Icon name={isMine ? "send" : "cards"} size={13} />
                          <span>
                            {isMine ? "我发出" : signerOf(c)} ·{" "}
                            {isMsg ? "心里话" : "小邀请"}
                          </span>
                        </span>
                        <div className="d1-heart-head-right">
                          {!isMsg && c.status === "accepted" ? (
                            <Link
                              className="d1-heart-status is-agreed"
                              to={`/spaces/${id}/tasks`}
                              onClick={(e) => e.stopPropagation()}
                            >
                              <Icon name="check" size={11} />
                              已成约定
                            </Link>
                          ) : (
                            statusLabel && (
                              <span
                                className={`d1-heart-status${waitingMe ? " is-waiting" : ""}`}
                              >
                                {statusLabel}
                              </span>
                            )
                          )}
                          {isMsg && c.status !== "withdrawn" && (
                            <CardReplyAction
                              cardId={c.id}
                              isRecipient={c.recipient_id === user}
                              busy={busy}
                              open={replyCard === c.id}
                              onClick={() => setReplyCard(c.id)}
                            />
                          )}
                          {isMine && c.status === "sent" && (
                            <button
                              type="button"
                              className="wish-header-action"
                              disabled={busy}
                              onClick={(e) => {
                                e.stopPropagation();
                                void act(c.id, "withdraw");
                              }}
                            >
                              撤回
                            </button>
                          )}
                          {isMine && isMsg && c.status === "withdrawn" && (
                            <button
                              type="button"
                              className="wish-header-action"
                              disabled={busy}
                              onClick={(e) => {
                                e.stopPropagation();
                                void act(c.id, "delete");
                              }}
                            >
                              删除
                            </button>
                          )}
                        </div>
                      </header>

                      {isMsg && c.status === "withdrawn" ? (
                        <p className="d1-heart-withdrawn">这句心里话已撤回</p>
                      ) : (
                        <div className="d1-heart-main">
                          <div className="d1-heart-copy">
                            <p className="d1-heart-text is-clamped">
                              {meta.text}
                            </p>
                            {!isMsg && (meta.when || meta.where) && (
                              <div className="d1-heart-meta-tags">
                                {meta.when && (
                                  <span className="d1-heart-meta-tag">
                                    <Icon name="calendar" size={12} />
                                    {formatWhen(meta.when)}
                                  </span>
                                )}
                                {meta.where && (
                                  <span className="d1-heart-meta-tag">
                                    <svg
                                      width="12"
                                      height="12"
                                      viewBox="0 0 24 24"
                                      fill="none"
                                      stroke="currentColor"
                                      strokeWidth="2"
                                      strokeLinecap="round"
                                      strokeLinejoin="round"
                                      aria-hidden="true"
                                    >
                                      <path d="M12 21s-6-5.6-6-10.5a6 6 0 1 1 12 0C18 15.4 12 21 12 21Z" />
                                      <circle cx="12" cy="10.5" r="2.2" />
                                    </svg>
                                    {meta.where}
                                  </span>
                                )}
                              </div>
                            )}
                          </div>
                          <span className="d1-heart-stamp" aria-hidden="true">
                            <MoodSticker
                              mood={isMsg ? "肯定" : "期待"}
                              decorative
                            />
                          </span>
                        </div>
                      )}

                      {c.status === "revise" && isMine && (
                        <ReviseSuggestion
                          cardId={c.id}
                          recipientId={c.recipient_id}
                          round={c.adjustment_round}
                          updatedAt={c.updated_at}
                        />
                      )}

                      {c.status === "revise" && c.recipient_id === user && (
                        <div className="wish-reply-display">
                          <p>等待对方更新邀请</p>
                        </div>
                      )}

                      {isMsg && c.status !== "withdrawn" && (
                        <CardReply
                          cardId={c.id}
                          isRecipient={c.recipient_id === user}
                          open={replyCard === c.id}
                          onClose={() => setReplyCard(null)}
                          busy={busy}
                          onSend={async (content) => {
                            await act(c.id, "respond", undefined, content);
                          }}
                        />
                      )}
                    </article>
                  );
                })}
              </div>
            </section>
          ))}
        </div>

        {hasNextPage && (
          <div className="list-load-more">
            <Button
              variant="outline"
              disabled={isFetchingNextPage}
              onClick={() => void fetchNextPage()}
            >
              {isFetchingNextPage ? "正在加载…" : "加载更早的卡片"}
            </Button>
          </div>
        )}

        {changed && (
          <p role="alert">
            邀请已更新，请关闭后重新查看。
            <button
              type="button"
              className="text-action"
              onClick={closeDetailModal}
            >
              关闭
            </button>
          </p>
        )}
        {detailCard &&
          !changed &&
          typeof document !== "undefined" &&
          (() => {
            const isMine = detailCard.sender_id === user;
            const isMsg = detailCard.kind === "message";
            const meta = isMsg
              ? { text: detailCard.public_content, when: "", where: "" }
              : splitInviteMeta(detailCard.public_content);
            const waitingMe = !isMsg && detailCard.status === "sent" && !isMine;
            const statusLabel = statusNames(
              detailCard.status,
              isMine,
              detailCard.kind,
            );
            return createPortal(
              <div
                className="calendar-modal-backdrop"
                role="presentation"
                onClick={(e) => {
                  if (e.target === e.currentTarget) closeDetailModal();
                }}
              >
                <div
                  className="calendar-modal d1-card-detail-modal"
                  role="dialog"
                  aria-modal="true"
                  aria-label={isMsg ? "心里话详情" : "小邀请详情"}
                >
                  <header className="calendar-modal-head">
                    <div className="d1-card-detail-meta">
                      <span className="d1-card-detail-from">
                        {isMine ? "我发出" : signerOf(detailCard)} ·{" "}
                        {isMsg ? "心里话" : "小邀请"}
                      </span>
                      {statusLabel && (
                        <span
                          className={`d1-heart-status${waitingMe ? " is-waiting" : !isMsg && detailCard.status === "accepted" ? " is-agreed" : ""}`}
                        >
                          {statusLabel}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      className="calendar-modal-close"
                      aria-label="关闭详情"
                      onClick={closeDetailModal}
                    >
                      ×
                    </button>
                  </header>

                  <div
                    className={`d1-card-detail-sheet ${isMsg ? "is-message" : "is-invite"}`}
                  >
                    <div className="d1-card-detail-scroll">
                      {isMsg && detailCard.status === "withdrawn" ? (
                        <p className="d1-heart-withdrawn">这句心里话已撤回</p>
                      ) : (
                        <p className="d1-card-detail-body">{meta.text}</p>
                      )}
                    </div>

                    {!isMsg && (meta.when || meta.where) && (
                      <div className="d1-heart-meta-tags">
                        {meta.when && (
                          <span className="d1-heart-meta-tag">
                            <Icon name="calendar" size={12} />
                            {formatWhen(meta.when)}
                          </span>
                        )}
                        {meta.where && (
                          <span className="d1-heart-meta-tag">
                            <svg
                              width="12"
                              height="12"
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              aria-hidden="true"
                            >
                              <path d="M12 21s-6-5.6-6-10.5a6 6 0 1 1 12 0C18 15.4 12 21 12 21Z" />
                              <circle cx="12" cy="10.5" r="2.2" />
                            </svg>
                            {meta.where}
                          </span>
                        )}
                      </div>
                    )}

                    <footer className="d1-card-detail-sign">
                      <time dateTime={detailCard.created_at}>
                        {new Date(detailCard.created_at).toLocaleDateString(
                          "zh-CN",
                        )}
                      </time>
                      <span className="d1-heart-stamp" aria-hidden="true">
                        <MoodSticker
                          mood={isMsg ? "肯定" : "期待"}
                          decorative
                        />
                      </span>
                    </footer>
                  </div>

                  {waitingMe &&
                    (reviseCard === detailCard.id ? (
                      <form
                        className="wish-revise-form d1-card-detail-form"
                        onSubmit={async (e) => {
                          e.preventDefault();
                          const note = [
                            reviseWhen.trim() && `时间：${reviseWhen.trim()}`,
                            reviseWhere.trim() && `地点：${reviseWhere.trim()}`,
                          ]
                            .filter(Boolean)
                            .join("\n");
                          await act(
                            detailCard.id,
                            "reply",
                            "revise",
                            note || undefined,
                          );
                          closeDetailModal();
                        }}
                      >
                        <div className="compose-meta-grid">
                          <label>
                            时间
                            <TimePicker
                              value={reviseWhen}
                              onChange={setReviseWhen}
                            />
                          </label>
                          <label>
                            地点
                            <input
                              maxLength={80}
                              value={reviseWhere}
                              onChange={(e) => setReviseWhere(e.target.value)}
                              placeholder="例如：市中心咖啡馆"
                            />
                          </label>
                        </div>
                        <div className="d1-heart-actions">
                          <Button
                            type="button"
                            variant="outline"
                            className="d1-heart-btn-sub"
                            disabled={busy}
                            onClick={() => setReviseCard(null)}
                          >
                            返回
                          </Button>
                          <Button
                            className="d1-heart-btn-primary"
                            disabled={busy}
                          >
                            提出调整
                          </Button>
                        </div>
                      </form>
                    ) : (
                      <div className="d1-invite-decision-stack">
                        <button
                          type="button"
                          className="d1-decision-accept"
                          disabled={busy}
                          onClick={async () => {
                            await act(detailCard.id, "reply", "accepted");
                            closeDetailModal();
                          }}
                        >
                          <Icon name="check" size={16} />
                          <span>接受邀请</span>
                        </button>
                        <div className="d1-decision-secondary-row">
                          <button
                            type="button"
                            className="d1-decision-adjust"
                            disabled={busy}
                            onClick={() => setReviseCard(detailCard.id)}
                          >
                            <Icon name="calendar" size={15} />
                            <span>调整一下</span>
                          </button>
                          <button
                            type="button"
                            className="d1-decision-decline"
                            disabled={busy}
                            onClick={async () => {
                              await act(detailCard.id, "reply", "declined");
                              closeDetailModal();
                            }}
                          >
                            <span>先婉拒</span>
                          </button>
                        </div>
                      </div>
                    ))}

                  {!isMsg && detailCard.status === "accepted" && (
                    <Link
                      className="d1-step-link-btn d1-card-detail-agree"
                      to={`/spaces/${id}/tasks`}
                      onClick={closeDetailModal}
                    >
                      <span>查看这项共同约定</span>
                      <Icon name="next" size={16} />
                    </Link>
                  )}

                  {detailCard.status === "revise" && isMine && (
                    <div className="d1-card-detail-form">
                      <ReviseSuggestion
                        cardId={detailCard.id}
                        recipientId={detailCard.recipient_id}
                        round={detailCard.adjustment_round}
                        updatedAt={detailCard.updated_at}
                      />
                      {reproposeCard === detailCard.id ? (
                        <form
                          className="wish-revise-form"
                          onSubmit={async (e) => {
                            e.preventDefault();
                            if (!reproposeContent.trim()) return;
                            const combined = [
                              reproposeContent.trim(),
                              reproposeWhen.trim() &&
                                `时间：${reproposeWhen.trim()}`,
                              reproposeWhere.trim() &&
                                `地点：${reproposeWhere.trim()}`,
                            ]
                              .filter(Boolean)
                              .join("\n");
                            await act(
                              detailCard.id,
                              "repropose",
                              undefined,
                              combined,
                            );
                            closeDetailModal();
                          }}
                        >
                          <textarea
                            maxLength={600}
                            autoFocus
                            value={reproposeContent}
                            onChange={(e) =>
                              setReproposeContent(e.target.value)
                            }
                            placeholder="调整后的邀请内容……"
                          />
                          <div className="compose-meta-grid">
                            <label>
                              时间
                              <TimePicker
                                value={reproposeWhen}
                                onChange={setReproposeWhen}
                              />
                            </label>
                            <label>
                              地点
                              <input
                                maxLength={80}
                                value={reproposeWhere}
                                onChange={(e) =>
                                  setReproposeWhere(e.target.value)
                                }
                                placeholder="例如：市中心咖啡馆"
                              />
                            </label>
                          </div>
                          <div className="d1-heart-actions">
                            <Button
                              type="button"
                              variant="outline"
                              className="d1-heart-btn-sub"
                              disabled={busy}
                              onClick={() => setReproposeCard(null)}
                            >
                              返回
                            </Button>
                            <Button
                              className="d1-heart-btn-primary"
                              disabled={busy || !reproposeContent.trim()}
                            >
                              重新发出
                            </Button>
                          </div>
                        </form>
                      ) : (
                        <Button
                          variant="outline"
                          className="d1-heart-btn-sub"
                          style={{ width: "100%", marginTop: 10 }}
                          disabled={busy}
                          onClick={() => {
                            setReproposeCard(detailCard.id);
                            setReproposeContent(meta.text);
                            setReproposeWhen(meta.when);
                            setReproposeWhere(meta.where);
                          }}
                        >
                          调整并重新发出
                        </Button>
                      )}
                    </div>
                  )}

                  {isMsg && detailCard.status !== "withdrawn" && (
                    <div className="d1-card-detail-reply">
                      <CardReply
                        cardId={detailCard.id}
                        isRecipient={detailCard.recipient_id === user}
                        open={detailCard.recipient_id === user}
                        onClose={() => {}}
                        busy={busy}
                        onSend={async (content) => {
                          await act(
                            detailCard.id,
                            "respond",
                            undefined,
                            content,
                          );
                        }}
                      />
                    </div>
                  )}
                </div>
              </div>,
              document.body,
            );
          })()}
      </div>
    </PullToRefresh>
  );
}

export function CardChoices({ id }: { id: string }) {
  return (
    <div className="d1-card-choice-grid">
      <Link
        className="d1-art-door is-pair d1-card-choice tone-rose has-crayon-fx"
        to={`/spaces/${id}/cards/new/message`}
      >
        <CrayonHeartLetterScene />
        <span className="d1-art-door-copy">
          <strong className="d1-art-door-title">说句心里话</strong>
          <small className="d1-art-door-sub">写一封暖心短笺</small>
        </span>
        <span className="d1-art-door-badge">去写信</span>
      </Link>
      <Link
        className="d1-art-door is-pair d1-card-choice tone-sage has-crayon-fx"
        to={`/spaces/${id}/cards/new/invitation`}
      >
        <CrayonInviteScene />
        <span className="d1-art-door-copy">
          <strong className="d1-art-door-title">发个小邀请</strong>
          <small className="d1-art-door-sub">约个时间见一面</small>
        </span>
        <span className="d1-art-door-badge">发邀请</span>
      </Link>
    </div>
  );
}

function formatShortInviteDate(day: string, today: string) {
  if (day === today) return "今天";
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!m) return day;
  const tm = /^(\d{4})-(\d{2})-(\d{2})$/.exec(today);
  if (tm) {
    const diff = Math.round(
      (new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).getTime() -
        new Date(Number(tm[1]), Number(tm[2]) - 1, Number(tm[3])).getTime()) /
        86_400_000,
    );
    if (diff === 1) return "明天";
    if (diff === -1) return "昨天";
  }
  return `${Number(m[2])}月${Number(m[3])}日`;
}

export function CardComposer() {
  const { id = "", kind } = useParams();
  const location = useLocation();
  const queryClient = useQueryClient();
  const draftState = (location.state ?? null) as {
    draftContent?: string;
    draftTitle?: string;
    sourceMessageId?: string;
    draftIndex?: number;
  } | null;
  const initialDraftText =
    kind === "message"
      ? (draftState?.draftContent ?? draftState?.draftTitle ?? "").slice(0, 600)
      : "";
  const { spaces } = useSpaces();
  const isCompanion = !!spaces.find((item) => item.id === id)?.is_companion;
  const invite = kind === "invitation";
  const navigate = useNavigate();
  const { send } = useCards(id);
  const myProfile = useProfile().data;
  const dialog = useRef<HTMLDialogElement>(null);
  const [content, setContent] = useState(initialDraftText);
  const [when, setWhen] = useState("");
  const [where, setWhere] = useState("");
  const [seal, setSeal] = useState<"平静" | "肯定" | "期待" | "想念">(
    invite ? "期待" : "平静",
  );
  const [sealOpen, setSealOpen] = useState(false);
  const today = dayKey(new Date());
  const [calOpen, setCalOpen] = useState(false);
  const [calMonth, setCalMonth] = useState(() => today.slice(0, 7));
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const prevKindRef = useRef(kind);

  useEffect(() => {
    if (prevKindRef.current === kind) return;
    prevKindRef.current = kind;
    setContent("");
    setWhen("");
    setWhere("");
    setSeal(kind === "invitation" ? "期待" : "平静");
    setSealOpen(false);
    setCalOpen(false);
    setRequestId(crypto.randomUUID());
    setError("");
  }, [kind]);

  useEffect(() => {
    if (!sealOpen && !calOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSealOpen(false);
        setCalOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sealOpen, calOpen]);

  const publicContent = [
    content.trim(),
    when.trim() ? "时间：" + when.trim() : "",
    where.trim() ? "地点：" + where.trim() : "",
  ]
    .filter(Boolean)
    .join("\n");

  if (kind !== "message" && kind !== "invitation")
    return (
      <div className="cards-page">
        <div className="prototype-top">
          <Link className="back" to={"/spaces/" + id + "/cards"}>
            <Icon name="back" size={17} /> 传达心意
          </Link>
        </div>
        <h1 className="d1-agreements-title">想传达什么？</h1>
        <p className="compose-intro">
          <span className="mini-illustration">
            <Icon name="words" size={26} />
          </span>
          一份心意不一定要对方做决定，也可以是一句刚好想说的话。
        </p>
        <CardChoices id={id} />
        {!isCompanion && (
          <>
            <p className="privacy-footnote">
              <Icon name="lock" size={16} />
              需要协调多人的时间、预算或复杂分歧？直接使用「一起决定」。
            </p>
            <Button asChild variant="outline">
              <Link to={`/spaces/${id}/negotiations`}>转到一起决定</Link>
            </Button>
          </>
        )}
      </div>
    );

  const overLimit = publicContent.length > 600;
  return (
    <div className="cards-page card-compose-page">
      <div className="prototype-top">
        <Link className="back" to={"/spaces/" + id + "/cards"}>
          <Icon name="back" size={17} /> 传达心意
        </Link>
      </div>
      <h1 className="d1-agreements-title">
        {invite ? "发个小邀请" : "说句心里话"}
      </h1>

      <form
        className="d1-journal-composer d1-card-composer"
        onSubmit={(e) => {
          e.preventDefault();
          setError("");
          dialog.current?.showModal();
        }}
      >
        <label className="d1-journal-field">
          <span className="sr-only">
            {invite ? "你想邀请对方做什么？" : "想对对方说什么？"}
          </span>
          <textarea
            aria-label="想对你说"
            required
            rows={4}
            maxLength={600}
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              setRequestId(crypto.randomUUID());
            }}
            placeholder={
              invite
                ? "想约对方一起做什么？例如：周末去附近走走……"
                : "写一句想对对方说的心里话……"
            }
          />
        </label>
        {invite && (
          <div className="d1-invite-chips">
            <span className={`d1-date-chip-wrap${when ? " has-date" : ""}`}>
              <button
                type="button"
                className="d1-date-chip"
                aria-label={
                  when
                    ? `约定日期：${formatShortInviteDate(when, today)}，点击修改`
                    : "选择约定日期"
                }
                aria-haspopup="dialog"
                aria-expanded={calOpen}
                onClick={() => {
                  setCalMonth((when || today).slice(0, 7));
                  setCalOpen(true);
                }}
              >
                <Icon name="calendar" size={15} />
                <span>
                  {when ? formatShortInviteDate(when, today) : "选择日期"}
                </span>
              </button>
              {when && (
                <button
                  type="button"
                  className="d1-date-chip-clear"
                  aria-label="清除日期"
                  onClick={() => {
                    setWhen("");
                    setRequestId(crypto.randomUUID());
                  }}
                >
                  ×
                </button>
              )}
            </span>
            <div className={`d1-place-chip${where.trim() ? " has-value" : ""}`}>
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M12 21s-6-5.6-6-10.5a6 6 0 1 1 12 0C18 15.4 12 21 12 21Z" />
                <circle cx="12" cy="10.5" r="2.2" />
              </svg>
              <input
                aria-label="地点（可选）"
                maxLength={80}
                value={where}
                onChange={(e) => {
                  setWhere(e.target.value);
                  setRequestId(crypto.randomUUID());
                }}
                placeholder="地点（可选）"
              />
            </div>
          </div>
        )}
        <div className="d1-journal-bar">
          <div className="d1-journal-bar-left">
            <button
              type="button"
              className={`d1-mood-chip${sealOpen ? " is-open" : ""}`}
              aria-label={`选择邮戳心情：${seal}`}
              aria-haspopup="dialog"
              aria-expanded={sealOpen}
              onClick={() => setSealOpen(true)}
            >
              <MoodSticker mood={seal} decorative />
              <span>{seal}</span>
            </button>
            <small
              className={
                overLimit ? "d1-journal-count is-over" : "d1-journal-count"
              }
            >
              {publicContent.length} / 600
            </small>
          </div>
          <div className="d1-journal-bar-right">
            <Button
              className="d1-journal-save"
              disabled={!content.trim() || overLimit}
            >
              预览发送
            </Button>
          </div>
        </div>
      </form>

      {sealOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setSealOpen(false);
            }}
          >
            <div
              className="calendar-modal d1-mood-modal"
              role="dialog"
              aria-modal="true"
              aria-label="选择邮戳心情"
            >
              <header className="calendar-modal-head">
                <h3>选择邮戳心情</h3>
                <button
                  type="button"
                  className="calendar-modal-close"
                  aria-label="关闭心情选择"
                  onClick={() => setSealOpen(false)}
                >
                  ×
                </button>
              </header>
              <div
                className="d1-mood-modal-grid"
                role="listbox"
                aria-label="邮戳心情"
              >
                {(["平静", "肯定", "期待", "想念"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className="d1-mood-option"
                    aria-label={m}
                    aria-pressed={seal === m}
                    onClick={() => {
                      setSeal(m);
                      setSealOpen(false);
                    }}
                  >
                    <MoodSticker mood={m} decorative />
                    <span>{m}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>,
          document.body,
        )}

      {calOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setCalOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label="选择约定日期"
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      setWhen(today);
                      setRequestId(crypto.randomUUID());
                      setCalOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {when && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        setWhen("");
                        setRequestId(crypto.randomUUID());
                        setCalOpen(false);
                      }}
                    >
                      清除
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setCalOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              <CalendarSheet
                month={calMonth}
                selected={when || undefined}
                today={today}
                onMonthChange={setCalMonth}
                onSelect={(day) => {
                  setWhen(day);
                  setRequestId(crypto.randomUUID());
                  setCalOpen(false);
                }}
              />
            </div>
          </div>,
          document.body,
        )}

      <div className="section-heading">
        <h2>信纸实时效果</h2>
        <small>对方收到的样子</small>
      </div>
      <div className="card-preview-panel">
        <Postcard
          content={publicContent}
          template={invite ? "plan" : "words"}
          preview
          signer={myProfile?.nickname}
          mood={seal}
        />
      </div>

      <dialog
        className="native-sheet d1-cal-sheet"
        ref={dialog}
        aria-labelledby="wish-preview-title"
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
      >
        <div className="d1-grabber" />
        <div className="form">
          <h2 id="wish-preview-title" className="d1-editorial-title">
            {invite ? "确认发送邀请" : "确认送出心里话"}
          </h2>
          <Postcard
            content={publicContent}
            template={invite ? "plan" : "words"}
            signer={myProfile?.nickname}
            mood={seal}
          />
          <p className="tiny-label">
            {isCompanion
              ? invite
                ? "接收方：Mango 猫狗。发出后会自动成为「和 Mango 的约定」里的小约定。"
                : "接收方：Mango 猫狗。送出后会很快收到 Mango 的一句回应。"
              : invite
                ? "接收方：当前空间的另一位成员。对方接受后才会成为共同约定。"
                : "接收方：当前空间的另一位成员。对方看到即可，无需回应。"}
          </p>
          {error && <p role="alert">{error}</p>}
          <Button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const source =
                  draftState?.sourceMessageId &&
                  !draftState.sourceMessageId.startsWith("local-") &&
                  typeof draftState.draftIndex === "number" &&
                  Number.isInteger(draftState.draftIndex) &&
                  draftState.draftIndex >= 0
                    ? {
                        sourceMessageId: draftState.sourceMessageId,
                        draftIndex: draftState.draftIndex,
                      }
                    : undefined;
                if (draftState?.draftIndex !== undefined && !source) {
                  throw Error("草案还未同步，请回到聊天刷新后再发送。");
                }
                await send(
                  publicContent,
                  requestId,
                  true,
                  invite ? "invitation" : "message",
                  source,
                );
                if (source) {
                  void queryClient.invalidateQueries({
                    queryKey: ["chat-messages"],
                  });
                }
                dialog.current?.close();
                navigate("/spaces/" + id + "/cards?filter=sent");
              } catch (e) {
                if (draftState?.sourceMessageId) {
                  void queryClient.invalidateQueries({
                    queryKey: ["chat-messages"],
                  });
                }
                setError(
                  e instanceof Error ? e.message : "发送失败，内容已保留",
                );
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy
              ? "正在送出…"
              : invite
                ? isCompanion
                  ? "确认并发送给 Mango"
                  : "确认发出邀请"
                : "确认送出心里话"}
          </Button>
          <Button
            variant="ghost"
            disabled={busy}
            onClick={() => dialog.current?.close()}
          >
            返回修改
          </Button>
        </div>
      </dialog>
    </div>
  );
}
