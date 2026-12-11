import { useEffect, useRef, useState } from "react";
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { requireClient } from "../../lib/api";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { DogcatScene } from "../../components/brand/dogcat";
import { PageIntro } from "../../components/page-primitives";
import { Postcard, splitInviteMeta, formatWhen } from "./postcard";
import { CardReply, CardReplyAction } from "./thread";
import {
  useCardActiveDays,
  useCards,
  useMemberNames,
  useWishReplies,
} from "./service";
import { friendlyDateLabel, groupByDate } from "../../lib/date-groups";
import { DateFilterButton } from "../../components/calendar-picker";
import { useSpaces } from "../spaces/service";
import { useProfile } from "../auth/profile";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
/** 邀请的状态文案随身份不同：发出方看到进度，接收方看到待办。心里话只有送达/撤回。 */
const statusNames = (
  status: string,
  mine: boolean,
  kind: string = "invitation",
) => {
  if (kind === "message") {
    return { sent: "已送达", withdrawn: "已撤回" }[status] ?? "心里话";
  }
  return (
    {
      sent: mine ? "等待对方" : "待你回应",
      accepted: "邀请已接受",
      revise: mine ? "对方希望调整" : "已提出调整",
      declined: "已婉拒",
      withdrawn: "已撤回",
    }[status] ?? "邀请"
  );
};
/** 日期选择器：选一个确定的日子，便于后续接入提醒。 */
function TimePicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <input
      type="date"
      className="time-picker"
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}
/** 邀请调整状态下，展示接收方提出的时间/地点建议（一句话）。 */
function ReviseSuggestion({
  cardId,
  recipientId,
}: {
  cardId: string;
  recipientId: string;
}) {
  const replies = useWishReplies(cardId);
  const suggestion = (replies.data ?? []).find(
    (r) => r.author_id === recipientId,
  );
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
  const { spaces } = useSpaces();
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
  const [calMonth, setCalMonth] = useState("");
  const [calOpen, setCalOpen] = useState(false);
  const {
    cards,
    waitingCount,
    waitingError,
    retryWaitingCount,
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
  const [reviseCard, setReviseCard] = useState<string | null>(null);
  const [reviseWhen, setReviseWhen] = useState("");
  const [reviseWhere, setReviseWhere] = useState("");
  const [reproposeCard, setReproposeCard] = useState<string | null>(null);
  const [reproposeContent, setReproposeContent] = useState("");
  const [reproposeWhen, setReproposeWhen] = useState("");
  const [reproposeWhere, setReproposeWhere] = useState("");
  const signerOf = (c: { sender_id: string }) =>
    (c.sender_id === user ? myProfile?.nickname : names?.[c.sender_id]) ||
    "知间朋友";
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const visible = cards;
  const cardGroups = groupByDate(visible);
  // 小邀请需要对方回应；心里话（message）不需要。
  const waiting = waitingCount;
  const act = async (
    cardId: string,
    name: "reply" | "withdraw" | "respond" | "repropose" | "delete",
    decision?: string,
    content?: string,
  ) => {
    const card = cards.find((c) => c.id === cardId);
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
      await action(cardId, name, decision, content);
    } catch (e) {
      setFailure(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="cards-page">
      <PageIntro
        kicker="A LITTLE NOTE"
        title="传达心意"
        description="想说的话可以直接送达；想一起做的事，可以发出一张小邀请。"
        to={"/spaces/" + id}
        back={backLabel}
      />
      <CardChoices id={id} />
      {!!waiting && (
        <p className="inbox-pulse">
          <Icon name="cards" size={16} />
          {waiting} 张邀请等你回应
        </p>
      )}
      {waitingError && (
        <p role="alert">
          {waitingError.message}
          <button type="button" className="text-action" onClick={() => void retryWaitingCount()}>重试</button>
        </p>
      )}
      <div className="section-heading">
        <h2>往来的心意</h2>
        <div className="heading-right-actions">
          <DateFilterButton
            value={selectedDate}
            onChange={setSelectedDate}
            activeDays={cardActiveDays.data}
            loadingDays={cardActiveDays.isLoading}
            daysError={cardActiveDays.error}
            onRetryDays={() => void cardActiveDays.refetch()}
            onMonthChange={setCalMonth}
            onOpenChange={setCalOpen}
          />
          <small>
            {hasNextPage ? `已加载 ${visible.length} 张` : `${visible.length} 张卡片`}
          </small>
        </div>
      </div>
      <div className="segmented" aria-label="筛选意愿卡">
        {[
          ["received", "收到的"],
          ["sent", "发出的"],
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
            {isCompanion
              ? "给 Mango 说句心里话，或约一件放松的小事。"
              : "说句心里话，或邀请对方一起做件小事。"}
          </p>
        </div>
      )}
      {cardGroups.map((group) => (
        <section className="date-group-section" key={group.key}>
          <div className="date-group-heading">
            <span>{group.label}</span>
          </div>
          {group.items.map((c) => (
        <article className="card sent-card" key={c.id}>
          <div className="wish-status">
            <span className="tiny-label">
              <Icon name={c.sender_id === user ? "send" : "cards"} size={16} />
              {(c.sender_id === user
                ? "我发出的"
                : isCompanion
                  ? "Mango 发来的"
                  : "对方发来的") + (c.kind === "message" ? "心里话" : "邀请")}
              {""}
            </span>
            <div className="wish-status-side">
              <span
                className={
                  "wish-delivery" +
                  (c.status === "sent" && c.kind !== "message"
                    ? " is-waiting"
                    : "")
                }
              >
                {statusNames(c.status, c.sender_id === user, c.kind)}
              </span>
              {c.kind === "message" && c.status !== "withdrawn" && (
                <CardReplyAction
                  cardId={c.id}
                  isRecipient={c.recipient_id === user}
                  busy={busy}
                  open={replyCard === c.id}
                  onClick={() => setReplyCard(c.id)}
                />
              )}
              {c.sender_id === user &&
                (c.status === "sent" ||
                  (c.kind === "message" && c.status === "withdrawn")) && (
                  <button
                    className="wish-header-action"
                    disabled={busy}
                    onClick={() => void act(c.id, "withdraw")}
                  >
                    撤回
                  </button>
                )}
            </div>
          </div>
          {c.kind === "message" && c.status === "withdrawn" ? (
            <p className="withdrawn-message">这句心里话已撤回</p>
          ) : (
            <Postcard
              content={c.public_content}
              date={c.created_at}
              template={c.kind === "message" ? "words" : "plan"}
              signer={signerOf(c)}
            />
          )}
          {c.status === "sent" &&
            c.recipient_id === user &&
            c.kind !== "message" &&
            (reviseCard === c.id ? (
              <form
                className="wish-revise-form"
                onSubmit={async (e) => {
                  e.preventDefault();
                  const note = [
                    reviseWhen.trim() && `时间：${reviseWhen.trim()}`,
                    reviseWhere.trim() && `地点：${reviseWhere.trim()}`,
                  ]
                    .filter(Boolean)
                    .join("\n");
                  await act(c.id, "reply", "revise", note || undefined);
                  setReviseCard(null);
                  setReviseWhen("");
                  setReviseWhere("");
                }}
              >
                <p className="tiny-label">什么时间方便？什么地点合适？</p>
                <div className="compose-meta-grid">
                  <label>
                    时间
                    <TimePicker value={reviseWhen} onChange={setReviseWhen} />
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
                <div className="row">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => {
                      setReviseCard(null);
                      setReviseWhen("");
                      setReviseWhere("");
                    }}
                  >
                    取消
                  </Button>
                  <Button disabled={busy}>提出调整</Button>
                </div>
              </form>
            ) : (
              <div className="wish-actions">
                <Button
                  disabled={busy}
                  onClick={() => void act(c.id, "reply", "accepted")}
                >
                  愿意
                </Button>
                <Button disabled={busy} onClick={() => setReviseCard(c.id)} variant="outline">
                  需要调整
                </Button>
                <Button
                  disabled={busy}
                  variant="ghost"
                  onClick={() => void act(c.id, "reply", "declined")}
                >
                  拒绝
                </Button>
              </div>
            ))}
          {c.status === "accepted" && (
            <Link
              className="accepted-agreement-link"
              to={`/spaces/${id}/tasks`}
            >
              <Icon name="check" size={16} />{" "}
              {isCompanion ? "去「一起决定」查看这项约定" : "查看这项共同约定"}{" "}
              <Icon name="next" size={16} />
            </Link>
          )}
          {c.status === "revise" && c.sender_id === user && (
            <>
              <ReviseSuggestion cardId={c.id} recipientId={c.recipient_id} />
              {reproposeCard === c.id ? (
                <form
                  className="wish-revise-form"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!reproposeContent.trim()) return;
                    const combined = [
                      reproposeContent.trim(),
                      reproposeWhen.trim() && `时间：${reproposeWhen.trim()}`,
                      reproposeWhere.trim() && `地点：${reproposeWhere.trim()}`,
                    ]
                      .filter(Boolean)
                      .join("\n");
                    await act(c.id, "repropose", undefined, combined);
                    setReproposeCard(null);
                    setReproposeContent("");
                    setReproposeWhen("");
                    setReproposeWhere("");
                  }}
                >
                  <label>
                    调整后的邀请
                    <textarea
                      maxLength={600}
                      autoFocus
                      value={reproposeContent}
                      onChange={(e) => setReproposeContent(e.target.value)}
                    />
                  </label>
                  <div className="compose-meta-grid">
                    <label>
                      时间（可选）
                      <TimePicker
                        value={reproposeWhen}
                        onChange={setReproposeWhen}
                      />
                    </label>
                    <label>
                      地点（可选）
                      <input
                        maxLength={80}
                        value={reproposeWhere}
                        onChange={(e) => setReproposeWhere(e.target.value)}
                        placeholder="例如：市中心咖啡馆"
                      />
                    </label>
                  </div>
                  <div className="row">
                    <Button
                      type="button"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => {
                        setReproposeCard(null);
                        setReproposeContent("");
                        setReproposeWhen("");
                        setReproposeWhere("");
                      }}
                    >
                      取消
                    </Button>
                    <Button disabled={busy || !reproposeContent.trim()}>
                      重新发出邀请
                    </Button>
                  </div>
                </form>
              ) : (
                <Button
                  variant="ghost"
                  className="wish-single-action"
                  disabled={busy}
                  onClick={() => {
                    const meta = splitInviteMeta(c.public_content);
                    setReproposeCard(c.id);
                    setReproposeContent(meta.text);
                    setReproposeWhen(meta.when);
                    setReproposeWhere(meta.where);
                  }}
                >
                  调整邀请
                </Button>
              )}
            </>
          )}
          {c.status === "revise" && c.recipient_id === user && (
            <div className="wish-reply-display">
              <p>等待对方更新邀请</p>
            </div>
          )}
          {c.kind === "message" && c.status !== "withdrawn" && (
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
          ))}
        </section>
      ))}
      {hasNextPage && (
        <div className="list-load-more">
          <Button
            variant="outline"
            disabled={isFetchingNextPage}
            onClick={() => void fetchNextPage()}
          >
            {isFetchingNextPage ? "正在加载…" : "加载更早的心意卡"}
          </Button>
        </div>
      )}
      <p className="privacy-footnote">
        <Icon name="lock" size={16} />
        {isCompanion
          ? "发给 Mango 的心里话会收到一句回应；小邀请会自动进入「一起决定」陪你完成。"
          : "心里话不会产生任务；只有双方接受的小邀请才会进入「我们的约定」。更复杂的分歧交给「一起决定」。"}
      </p>
    </div>
  );
}
export function CardChoices({ id }: { id: string }) {
  return (
    <div className="card-choice-grid doodle-choices">
      <Link
        className="choice-card note-choice"
        to={`/spaces/${id}/cards/new/message`}
      >
        <span className="choice-doodle">
          <DogcatScene name="words" />
        </span>
        <strong>说句心里话</strong>
        <small>关心、感谢，或分享此刻的心情</small>
        <span className="choice-action">
          写一封信 <Icon name="next" size={16} />
        </span>
      </Link>
      <Link
        className="choice-card invite-choice"
        to={`/spaces/${id}/cards/new/invitation`}
      >
        <span className="choice-doodle">
          <DogcatScene name="meet" />
        </span>
        <strong>发个小邀请</strong>
        <small>见个面、吃顿饭，或者一起散步</small>
        <span className="choice-action">
          发出邀请 <Icon name="next" size={16} />
        </span>
      </Link>
    </div>
  );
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
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const prevKindRef = useRef(kind);
  // 两种卡片是同一组件的不同路由；切换方式时必须丢弃上一种的草稿（保留首次进入时的预填草案）。
  useEffect(() => {
    if (prevKindRef.current === kind) return;
    prevKindRef.current = kind;
    setContent("");
    setWhen("");
    setWhere("");
    setRequestId(crypto.randomUUID());
    setError("");
  }, [kind]);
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
        <PageIntro
          kicker="WRITE A CARD"
          title="想传达什么？"
          description="选择一种真正不同的交流方式，而不是选卡片颜色。"
          to={"/spaces/" + id + "/cards"}
          back="传达心意"
        />
        <p className="compose-intro">
          <span className="mini-illustration">
            <Icon name="words" size={24} />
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
  return (
    <div className="cards-page card-compose-page">
      <PageIntro
        kicker={invite ? "A LITTLE INVITATION" : "A NOTE FOR YOU"}
        title={invite ? "发个小邀请" : "说句心里话"}
        description={
          invite
            ? "一句邀请就能开始；时间和地点不确定也没关系。"
            : "想感谢、关心、道歉，或者只是说声“最近好吗”。不需要对方作出承诺。"
        }
        to={"/spaces/" + id + "/cards"}
        back="传达心意"
      />
      <p className="composer-mode">
        {isCompanion
          ? invite
            ? "发给 Mango 后会自动放进「一起决定」"
            : "发给 Mango 后会收到一句温暖回应"
          : invite
            ? "对方可以接受或商量调整"
            : "对方可以看到，但不需要回应"}
      </p>
      <div className="card-preview-panel">
        <Postcard
          content={publicContent}
          template={invite ? "plan" : "words"}
          preview
          signer={myProfile?.nickname}
        />
      </div>
      <form
        className="card-editor form"
        onSubmit={(e) => {
          e.preventDefault();
          setError("");
          dialog.current?.showModal();
        }}
      >
        <label>
          {invite ? "你想邀请对方做什么？" : "想对对方说什么？"}
          <textarea
            aria-label="想对你说"
            required
            maxLength={600}
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              setRequestId(crypto.randomUUID());
            }}
            placeholder={
              invite
                ? "例如：周末一起去附近走走？"
                : "例如：谢谢你那天认真听我说话。"
            }
          />
        </label>
        <small className="compose-char-count">
          {publicContent.length} / 600
          {publicContent.length > 600 ? " · 含时间地点，请缩短内容" : ""}
        </small>
        {invite && (
          <div className="compose-meta-grid">
            <label>
              时间（可选）
              <TimePicker
                value={when}
                onChange={(v) => {
                  setWhen(v);
                  setRequestId(crypto.randomUUID());
                }}
              />
            </label>
            <label>
              地点（可选）
              <input
                maxLength={80}
                value={where}
                onChange={(e) => {
                  setWhere(e.target.value);
                  setRequestId(crypto.randomUUID());
                }}
                placeholder="例如：市中心咖啡馆"
              />
            </label>
          </div>
        )}
        <p className="privacy-footnote">
          <Icon name="lock" size={16} />
          {invite
            ? "仅发送邀请内容与填写的时间地点，不附加私人日记。"
            : "仅预览你写下的话，不附加私人记录。"}
        </p>
        <Button disabled={!content.trim() || publicContent.length > 600}>
          {invite ? "发出邀请" : "送出心里话"}
        </Button>
      </form>
      <dialog
        className="native-sheet"
        ref={dialog}
        aria-labelledby="wish-preview-title"
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
      >
        <div className="form">
          <h2 id="wish-preview-title">
            {invite ? "确认发送邀请" : "确认送出心里话"}
          </h2>
          <Postcard
            content={publicContent}
            template={invite ? "plan" : "words"}
            signer={myProfile?.nickname}
          />
          <p>
            {isCompanion
              ? invite
                ? "接收方：Mango 猫狗。发出后会自动成为「一起决定」里的小约定。"
                : "接收方：Mango 猫狗。送出后会很快收到 Mango 的一句回应。"
              : "接收方：当前空间的另一位成员。对方会看到上方完整内容。" +
                (invite
                  ? "对方接受后才会成为共同约定。"
                  : "对方看到即可，无需回应。")}
          </p>
          {error && <p role="alert">{error}</p>}
          <Button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await send(
                  publicContent,
                  requestId,
                  true,
                  invite ? "invitation" : "message",
                );
                if (
                  draftState?.sourceMessageId &&
                  !draftState.sourceMessageId.startsWith("local-") &&
                  typeof draftState.draftIndex === "number"
                ) {
                  void Promise.resolve(
                    requireClient().rpc("update_agent_message_draft_state", {
                      p_message: draftState.sourceMessageId,
                      p_index: draftState.draftIndex,
                      p_state: "saved",
                    }),
                  )
                    .then(() =>
                      queryClient.invalidateQueries({
                        queryKey: ["chat-messages"],
                      }),
                    )
                    .catch(() => {});
                }
                dialog.current?.close();
                navigate("/spaces/" + id + "/cards?filter=sent");
              } catch (e) {
                setError(
                  e instanceof Error ? e.message : "发送失败，内容已保留",
                );
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy
              ? "正在保存…"
              : invite
                ? isCompanion
                  ? "确认并发送给 Mango"
                  : "确认并发送给对方"
                : "确认送出"}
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
