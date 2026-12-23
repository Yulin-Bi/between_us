import { useCallback, useRef, useState } from "react";
import { useVisibleReceipts } from "./use-visible-receipts";
import { useNavigate } from "react-router-dom";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { CrayonDriftSeaScene } from "../../components/brand/crayon-fx";
import { MoodSticker } from "../../components/brand/dogcat";
import {
  AvatarLightbox,
  type AvatarPreviewTarget,
} from "../../components/avatar-lightbox";
import { useProfile } from "../auth/profile";
import { avatarCatalog } from "../auth/avatar-catalog";
import { AvatarImage } from "../../components/avatar-image";
import { fallbackProfile } from "../auth/profile-data";
import {
  BOTTLE_MOODS,
  CURRENT_USER_ID,
  formatRelativeTime,
  formatRemainingDuration,
  PLAZA_COMMENT_MAX,
  PLAZA_POST_MAX,
  type BottleMood,
  type PlazaPost,
  type PlazaSort,
  type PlazaTab,
} from "./data";
import { useActivityPost, usePlaza, usePlazaComments } from "./service";
import { PullToRefresh } from "../../components/pull-to-refresh";
import { hapticLight, hapticSelection } from "../../lib/native-ux";

export function PlazaPage() {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const profileQuery = useProfile();
  const profile = profileQuery.data ?? fallbackProfile;

  const [tab, setTab] = useState<PlazaTab>("all");
  const [sort, setSort] = useState<PlazaSort>("latest");

  const {
    state,
    postsLoading,
    hasMorePosts,
    isFetchingMorePosts,
    loadMorePosts,
    error,
    refresh,
    busy,
    now,
    isCoolingDown,
    cooldownRemainingMs,
    hasPendingReply,
    pendingRemainingMs,
    pickedToday,
    canPickToday,
    canThrow,
    unreadEchoCount,
    plazaActivity,
    markPlazaActivityRead,
    createPost,
    deletePost,
    hidePost,
    reportPost,
    toggleLike,
    addComment,
    deleteComment,
    throwBottle,
    pickBottle,
  } = usePlaza({ tab, sort });

  const [activePostId, setActivePostId] = useState<string | null>(null);
  const [activityId, setActivityId] = useState<string>();
  const commentVersion = useRef(0);
  const [menuPostId, setMenuPostId] = useState<string | null>(null);
  const [composeBody, setComposeBody] = useState("");
  const [composeAnonymous, setComposeAnonymous] = useState(false);
  const [commentDraft, setCommentDraft] = useState("");
  const [commentAnonymous, setCommentAnonymous] = useState(false);
  const [throwMood, setThrowMood] = useState<BottleMood>("平静");
  const [throwBody, setThrowBody] = useState("");
  const [toast, setToast] = useState("");
  const [previewAvatar, setPreviewAvatar] =
    useState<AvatarPreviewTarget | null>(null);

  const composeDialog = useRef<HTMLDialogElement>(null);
  const detailDialog = useRef<HTMLDialogElement>(null);
  const throwDialog = useRef<HTMLDialogElement>(null);
  const postMenuDialog = useRef<HTMLDialogElement>(null);

  const showToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? "" : cur));
    }, 3000);
  };

  const visiblePosts = state.posts;

  const target = useActivityPost(activityId);
  const activePost: PlazaPost | undefined = activityId
    ? target.data?.post
    : visiblePosts.find((p) => p.id === activePostId);

  const replies = usePlazaComments(activePost?.id);
  const comments = replies.data?.pages.flat().reverse() ?? [];
  const markVisible = useCallback(async (ids: string[]) => {
    if (!activityId) return;
    const comments = ids.filter((id) => id.startsWith("c:")).map((id) => id.slice(2));
    const likes = ids.filter((id) => id.startsWith("l:")).map((id) => id.slice(2));
    await markPlazaActivityRead(activityId, comments, likes);
  }, [activityId, markPlazaActivityRead]);
  const likeReceipts = target.data?.likeIds.map((id) => "l:" + id).join(",");
  const receipts = useVisibleReceipts(
    detailDialog, replies.isSuccess && target.isSuccess ? activityId : undefined,
    [likeReceipts, ...comments.map((c) => c.id)].join(","), markVisible,
  );

  const bottleState = isCoolingDown
    ? "cooldown"
    : hasPendingReply
      ? "pending"
      : "idle";

  const seaStatusLabel = isCoolingDown
    ? `冷静中 · 剩 ${formatRemainingDuration(cooldownRemainingMs)}`
    : hasPendingReply
      ? `待回应 · 剩 ${formatRemainingDuration(pendingRemainingMs)}`
      : canPickToday
        ? "今日可捞 1 次"
        : "今日已捞";

  const openDetail = (postId: string, activity = false) => {
    setActivityId(activity ? postId : undefined);
    commentVersion.current++;
    setActivePostId(postId);
    setCommentDraft("");
    setCommentAnonymous(false);
    detailDialog.current?.showModal();
  };

  const resolveAuthor = (item: {
    authorId: string;
    authorName: string;
    authorAvatar: number;
    anonymous?: boolean;
  }) => {
    const isMe = item.authorId === CURRENT_USER_ID;
    if (item.anonymous) {
      return {
        name: "匿名旅人",
        avatar: null as string | null,
        isMe,
        isAnonymous: true,
      };
    }
    if (isMe) {
      return {
        name: profile.nickname,
        avatar: avatarCatalog[profile.avatar] ?? avatarCatalog[0],
        isMe: true,
        isAnonymous: false,
      };
    }
    return {
      name: item.authorName,
      avatar: avatarCatalog[item.authorAvatar] ?? avatarCatalog[0],
      isMe: false,
      isAnonymous: false,
    };
  };

  const handleQuickPick = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (hasPendingReply || !canPickToday) {
      navigate("/plaza/sea");
      return;
    }
    const res = await pickBottle();
    if (res.ok) {
      navigate("/plaza/sea");
    } else if (res.code === "SEA_EMPTY") {
      navigate("/plaza/sea?calm=1");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const handleQuickThrow = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!canThrow) {
      showToast(
        `冷静期还剩 ${formatRemainingDuration(cooldownRemainingMs)}，暂时不能扔瓶。`,
      );
      return;
    }
    throwDialog.current?.showModal();
  };

  const handlePublish = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!composeBody.trim() || busy) return;
    const isAnon = composeAnonymous;
    const res = await createPost({
      body: composeBody,
      anonymous: isAnon,
    });
    if (res.ok) {
      setComposeBody("");
      setComposeAnonymous(false);
      composeDialog.current?.close();
      showToast(isAnon ? "已匿名发布到广场" : "已发布到广场");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const handleCommentSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activePost || !commentDraft.trim() || busy) return;
    const submitted = commentVersion.current;
    const res = await addComment(activePost.id, {
      body: commentDraft,
      anonymous: commentAnonymous,
    });
    if (res.ok) {
      if (submitted === commentVersion.current) setCommentDraft("");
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
      setThrowBody("");
      setThrowMood("平静");
      throwDialog.current?.close();
      showToast("匿名漂流瓶已扔进回声海。");
    } else if (res.error) {
      showToast(res.error);
    }
  };

  const openPostMenu = (postId: string) => {
    setMenuPostId(postId);
    postMenuDialog.current?.showModal();
  };

  return (
    <PullToRefresh onRefresh={refresh}>
      <div className="d1-plaza-page">
      <div className="d1-page-header">
        <h1>广场</h1>
      </div>

      {/* 回声海 · 漂流瓶活态入口卡 */}
      <section
        className={`d1-plaza-sea-card is-${bottleState}`}
        role="button"
        tabIndex={0}
        aria-label="进入回声海漂流瓶"
        onClick={() => navigate("/plaza/sea")}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            navigate("/plaza/sea");
          }
        }}
      >
        <CrayonDriftSeaScene bottleState={bottleState} />

        <div className="d1-plaza-sea-top">
          <div className="d1-plaza-sea-title">
            <strong>回声海</strong>
            <Icon name="next" size={15} />
          </div>
          <span
            className={`d1-drift-status-pill is-${bottleState}${!canPickToday && !hasPendingReply && !isCoolingDown ? " is-done" : ""}`}
          >
            {isCoolingDown && <Icon name="hourglass" size={12} />}
            {hasPendingReply && <Icon name="clock" size={12} />}
            {seaStatusLabel}
          </span>
        </div>

        <div className="d1-plaza-sea-actions">
          <button
            type="button"
            className="d1-drift-sea-btn is-primary"
            disabled={
              busy || isCoolingDown || (!canPickToday && !hasPendingReply)
            }
            onClick={(e) => void handleQuickPick(e)}
          >
            <Icon name="waves" size={15} />
            <span>
              {hasPendingReply
                ? "继续回应瓶子"
                : isCoolingDown
                  ? "暂停捞瓶"
                  : pickedToday
                    ? "今日已捞"
                    : "捞一只瓶子"}
            </span>
          </button>

          <button
            type="button"
            className="d1-drift-sea-btn"
            disabled={!canThrow}
            onClick={handleQuickThrow}
          >
            <Icon name="anonymous" size={15} />
            <span>{canThrow ? "匿名扔瓶子" : "暂停扔瓶"}</span>
          </button>
        </div>
      </section>

      {/* 收到漂流瓶回音时的温柔轻提醒条 */}
      {unreadEchoCount > 0 && (
        <button
          type="button"
          className="d1-plaza-echo-banner"
          onClick={() => {
            navigate("/plaza/sea?tab=thrown");
          }}
        >
          <span className="d1-plaza-echo-dot" aria-hidden="true" />
          <span className="d1-plaza-echo-text">
            你在回声海扔出的瓶子，收到了 {unreadEchoCount} 句匿名回音
          </span>
          <Icon name="next" size={14} />
        </button>
      )}

      {/* 广场帖子收到新评论 / 共鸣时的轻提醒条 */}
      {plazaActivity.totalUnread > 0 && (
        <button
          type="button"
          className="d1-plaza-echo-banner"
          onClick={() => {
            const targetId = plazaActivity.latestPostId;
            if (targetId) openDetail(targetId, true);
            else showToast("暂时找不到对应的发言，请刷新后再试。");
          }}
        >
          <span className="d1-plaza-echo-dot" aria-hidden="true" />
          <span className="d1-plaza-echo-text">
            你的广场发言收到了{" "}
            {plazaActivity.unreadComments > 0
              ? `${plazaActivity.unreadComments} 条新评论`
              : `${plazaActivity.unreadLikes} 次新共鸣`}
            {plazaActivity.unreadComments > 0 && plazaActivity.unreadLikes > 0
              ? `和 ${plazaActivity.unreadLikes} 次共鸣`
              : ""}
          </span>
          <Icon name="next" size={14} />
        </button>
      )}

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

      {/* 发言筛选 + 最新/最热排序 + 右侧圆润加号 */}
      <div className="d1-plaza-toolbar">
        <div
          className="segmented d1-plaza-filter"
          role="tablist"
          aria-label="广场发言筛选"
        >
          <button
            type="button"
            role="tab"
            aria-pressed={tab === "all"}
            aria-selected={tab === "all"}
            onClick={() => setTab("all")}
          >
            全部
          </button>
          <button
            type="button"
            role="tab"
            aria-pressed={tab === "mine"}
            aria-selected={tab === "mine"}
            onClick={() => setTab("mine")}
          >
            我发的
          </button>
        </div>

        <div
          className="d1-plaza-sort"
          role="tablist"
          aria-label="广场发言排序"
        >
          <button
            type="button"
            role="tab"
            aria-pressed={sort === "latest"}
            aria-selected={sort === "latest"}
            onClick={() => setSort("latest")}
          >
            最新
          </button>
          <button
            type="button"
            role="tab"
            aria-pressed={sort === "hot"}
            aria-selected={sort === "hot"}
            onClick={() => setSort("hot")}
          >
            最热
          </button>
        </div>

        <button
          type="button"
          className="d1-icon-circle"
          aria-label="发表新发言"
          onClick={() => composeDialog.current?.showModal()}
        >
          <Icon name="plus" size={19} weight="bold" />
        </button>
      </div>

      {/* 广场发言流 */}
      {postsLoading ? (
        <Loading variant="feed" label="正在打开广场" />
      ) : visiblePosts.length === 0 && !hasMorePosts ? (
        <div className="d1-plaza-empty-card">
          <img
            className="d1-empty-art"
            src="/assets/dogcat/scenes-new/dogcat-empty-notes-light.webp"
            alt=""
            aria-hidden="true"
          />
          <p>
            {tab === "mine"
              ? "你还没有发过言，想留下一段今天的心情吗？"
              : "广场还很安静，来写下第一条此刻的感受吧。"}
          </p>
          <Button
            type="button"
            onClick={() => composeDialog.current?.showModal()}
          >
            写第一条发言
          </Button>
        </div>
      ) : (
        <div className="d1-plaza-feed">
          {visiblePosts.map((post) => {
            const author = resolveAuthor(post);
            return (
              <article key={post.id} className="d1-plaza-post">
                <div className="d1-plaza-post-head">
                  {author.avatar ? (
                    <button
                      type="button"
                      className="d1-plaza-avatar d1-avatar-zoom-trigger"
                      aria-label={`查看${author.name}的头像`}
                      onClick={() =>
                        setPreviewAvatar({
                          src: author.avatar!,
                          label: author.name,
                        })
                      }
                    >
                      <AvatarImage src={author.avatar} size={30} />
                    </button>
                  ) : (
                    <span className="d1-plaza-avatar is-anon">
                      <Icon name="anonymous" size={18} />
                    </span>
                  )}
                  <div className="d1-plaza-author">
                    <div className="d1-plaza-author-row">
                      <strong>{author.name}</strong>
                      {author.isMe && (
                        <span className="d1-plaza-me-pill">我</span>
                      )}
                      {author.isMe && author.isAnonymous && (
                        <span className="d1-plaza-anon-pill">匿名中</span>
                      )}
                    </div>
                    <time>{formatRelativeTime(post.createdAt, now)}</time>
                  </div>
                  {!author.isMe && (
                    <button
                      type="button"
                      className="d1-plaza-more-btn"
                      aria-label="更多操作"
                      onClick={() => openPostMenu(post.id)}
                    >
                      <Icon name="more" size={18} weight="bold" />
                    </button>
                  )}
                </div>

                <button
                  type="button"
                  className="d1-plaza-post-body-btn"
                  onClick={() => openDetail(post.id)}
                >
                  <p
                    className={
                      post.body.length > 130 ||
                      post.body.split("\n").length > 5
                        ? "d1-plaza-post-body-clamped"
                        : undefined
                    }
                  >
                    {post.body}
                  </p>
                  {(post.body.length > 130 ||
                    post.body.split("\n").length > 5) && (
                    <span className="d1-plaza-read-more">展开全文</span>
                  )}
                </button>

                <div className="d1-plaza-post-foot">
                  <button
                    type="button"
                    className={`d1-plaza-act${post.likedByMe ? " is-liked" : ""}`}
                    aria-pressed={post.likedByMe}
                    onClick={() => {
                      hapticSelection();
                      void toggleLike(post.id);
                    }}
                  >
                    <Icon
                      name="words"
                      size={16}
                      weight={post.likedByMe ? "fill" : "regular"}
                    />
                    <span>{post.likes > 0 ? post.likes : "共鸣"}</span>
                  </button>

                  <button
                    type="button"
                    className="d1-plaza-act"
                    onClick={() => openDetail(post.id)}
                  >
                    <Icon name="chat" size={16} />
                    <span>
                      {post.commentCount > 0 ? post.commentCount : "评论"}
                    </span>
                  </button>

                  {author.isMe && (
                    <button
                      type="button"
                      className="d1-plaza-act is-delete"
                      aria-label="删除这条发言"
                      onClick={async () => {
                        if (!(await confirm("删除后将无法恢复，确定删除这条发言吗？", "删除发言？", "danger")))
                          return;
                        const res = await deletePost(post.id);
                        showToast(
                          res.ok
                            ? "已删除这条发言"
                            : (res.error ?? "删除失败"),
                        );
                      }}
                    >
                      <Icon name="trash" size={15} />
                    </button>
                  )}
                </div>
              </article>
            );
          })}
          {hasMorePosts && (
            <div className="d1-list-load-more">
              <Button
                type="button"
                variant="ghost"
                disabled={isFetchingMorePosts}
                onClick={() => void loadMorePosts()}
              >
                {isFetchingMorePosts ? "正在加载…" : "加载更多发言"}
              </Button>
            </div>
          )}
        </div>
      )}

      {/* 发表新发言弹窗 */}
      <dialog
        ref={composeDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="plaza-compose-title"
      >
        <div className="d1-grabber" />
        <form
          className="d1-plaza-sheet-form"
          onSubmit={(e) => void handlePublish(e)}
        >
          <div className="d1-plaza-sheet-head">
            <h2 id="plaza-compose-title" className="d1-editorial-title">
              在广场说点什么
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => composeDialog.current?.close()}
            >
              <Icon name="close" size={18} />
            </Button>
          </div>

          <div className="d1-plaza-paper-box">
            <textarea
              rows={4}
              maxLength={PLAZA_POST_MAX}
              required
              value={composeBody}
              onChange={(e) => setComposeBody(e.target.value)}
              placeholder="写下今天的小事、感受，或者想说的话…"
              aria-label="发言内容"
            />
            <div className="d1-plaza-paper-foot">
              <span className="d1-plaza-composer-id">
                {composeAnonymous ? (
                  <>
                    <Icon name="anonymous" size={15} />
                    以「匿名旅人」身份发言
                  </>
                ) : (
                  <>
                    <AvatarImage
                      src={avatarCatalog[profile.avatar] ?? avatarCatalog[0]}
                      size={20}
                    />
                    以「{profile.nickname}」身份发言
                  </>
                )}
              </span>
              <span className="d1-plaza-char-count">
                {composeBody.length}/{PLAZA_POST_MAX}
              </span>
            </div>
          </div>

          <div className="d1-plaza-anon-row">
            <div>
              <strong>匿名发布</strong>
              <span>开启后对其他人隐藏你的昵称与头像</span>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={composeAnonymous}
              aria-label="匿名发布"
              className={`d1-ios-switch${composeAnonymous ? " is-on" : ""}`}
              onClick={() => setComposeAnonymous((v) => !v)}
            >
              <span className="d1-ios-switch-thumb" />
            </button>
          </div>

          <Button
            type="submit"
            className="d1-plaza-submit-btn"
            disabled={!composeBody.trim()}
            loading={busy}
          >
            发布到广场
          </Button>
        </form>
      </dialog>

      {/* 发言详情与评论弹窗 */}
      <dialog
        ref={detailDialog}
        onClose={() => {
          setActivePostId(null);
          setActivityId(undefined);
          commentVersion.current++;
        }}
        className="native-sheet d1-cal-sheet d1-plaza-detail-sheet"
        aria-labelledby="plaza-detail-title"
      >
        <div className="d1-grabber" />
        {!activePost && (
          <div className="d1-plaza-sheet-form">
            <h2 id="plaza-detail-title" className="d1-editorial-title">发言详情</h2>
            {activityId && target.isLoading ? <Loading variant="detail" label="正在打开互动" /> : (
              <p role="alert">{target.error?.message ?? "这条发言已删除或暂时不可见。"}</p>
            )}
            <Button type="button" variant="ghost" onClick={() => detailDialog.current?.close()}>
              关闭
            </Button>
          </div>
        )}
        {activePost &&
          (() => {
            const author = resolveAuthor(activePost);
            return (
              <div className="d1-plaza-detail-wrap">
                <div className="d1-plaza-sheet-head">
                  <h2 id="plaza-detail-title" className="d1-editorial-title">
                    发言详情
                  </h2>
                  <Button
                    type="button"
                    variant="ghost"
                    className="icon-button"
                    aria-label="关闭"
                    onClick={() => detailDialog.current?.close()}
                  >
                    <Icon name="close" size={18} />
                  </Button>
                </div>

                <div className="d1-plaza-detail-scroll">
                    {receipts.failed && (
                      <p role="alert">
                        标记已读失败，提醒已保留。
                        <button className="text-action" type="button" onClick={() => void receipts.retry()}>重试</button>
                      </p>
                    )}
                  <div className="d1-plaza-post-head">
                    {author.avatar ? (
                      <button
                        type="button"
                        className="d1-plaza-avatar d1-avatar-zoom-trigger"
                        aria-label={`查看${author.name}的头像`}
                        onClick={() =>
                          setPreviewAvatar({
                            src: author.avatar!,
                            label: author.name,
                          })
                        }
                      >
                        <AvatarImage src={author.avatar} size={30} />
                      </button>
                    ) : (
                      <span className="d1-plaza-avatar is-anon">
                        <Icon name="anonymous" size={18} />
                      </span>
                    )}
                    <div className="d1-plaza-author">
                      <div className="d1-plaza-author-row">
                        <strong>{author.name}</strong>
                        {author.isMe && (
                          <span className="d1-plaza-me-pill">我</span>
                        )}
                      </div>
                      <time>
                        {formatRelativeTime(activePost.createdAt, now)}
                      </time>
                    </div>
                  </div>

                  <p className="d1-plaza-detail-body">{activePost.body}</p>

                  <div className="d1-plaza-detail-stats">
                    <button
                      type="button"
                      className={`d1-plaza-act${activePost.likedByMe ? " is-liked" : ""}`}
                      onClick={() => void toggleLike(activePost.id)}
                    >
                      <Icon
                        name="words"
                        size={16}
                        weight={activePost.likedByMe ? "fill" : "regular"}
                      />
                      <span data-receipt={likeReceipts || undefined}>{activePost.likes} 人共鸣</span>
                    </button>
                    <span className="d1-plaza-comment-count">
                      评论 {activePost.commentCount}
                    </span>
                  </div>

                  <div className="d1-plaza-comments">
                    {replies.hasNextPage && (
                      <button type="button" className="text-action"
                        disabled={replies.isFetchingNextPage}
                        onClick={() => void replies.fetchNextPage()}>
                        {replies.isFetchNextPageError ? "加载失败，重试" : "查看更早的评论"}
                      </button>
                    )}
                    {replies.isLoading ? (
                      <Loading variant="list" count={2} label="正在读取评论" />
                    ) : replies.isError && !comments.length ? (
                      <button type="button" className="text-action" onClick={() => void replies.refetch()}>
                        评论读取失败，点击重试
                      </button>
                    ) : comments.length === 0 ? (
                      <p className="d1-plaza-no-comments">
                        还没有评论，来留一句温暖的回应吧。
                      </p>
                    ) : (
                      comments.map((c) => {
                        const cAuthor = resolveAuthor(c);
                        return (
                          <div key={c.id} className="d1-plaza-comment-item">
                            {cAuthor.avatar ? (
                              <button
                                type="button"
                                className="d1-plaza-avatar is-sm d1-avatar-zoom-trigger"
                                aria-label={`查看${cAuthor.name}的头像`}
                                onClick={() =>
                                  setPreviewAvatar({
                                    src: cAuthor.avatar!,
                                    label: cAuthor.name,
                                  })
                                }
                              >
                                <AvatarImage src={cAuthor.avatar} size={24} />
                              </button>
                            ) : (
                              <span className="d1-plaza-avatar is-sm is-anon">
                                <Icon name="anonymous" size={14} />
                              </span>
                            )}
                            <div className="d1-plaza-comment-main">
                              <div className="d1-plaza-comment-meta">
                                <strong>{cAuthor.name}</strong>
                                <time>
                                  {formatRelativeTime(c.createdAt, now)}
                                </time>
                                {cAuthor.isMe && (
                                  <button
                                    type="button"
                                    className="d1-plaza-comment-del"
                                    aria-label="删除这条评论"
                                    onClick={async () => {
                                      if (!(await confirm("删除后将无法恢复，确定删除这条评论吗？", "删除评论？", "danger")))
                                        return;
                                      const res = await deleteComment(
                                        activePost.id,
                                        c.id,
                                      );
                                      if (!res.ok && res.error) {
                                        showToast(res.error);
                                      }
                                    }}
                                  >
                                    <Icon name="trash" size={13} />
                                  </button>
                                )}
                              </div>
                              <p data-receipt={cAuthor.isMe ? undefined : "c:" + c.id}>{c.body}</p>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>

                <form
                  className="d1-plaza-comment-bar"
                  onSubmit={(e) => void handleCommentSubmit(e)}
                >
                  <button
                    type="button"
                    className={`d1-plaza-comment-anon${commentAnonymous ? " is-active" : ""}`}
                    aria-pressed={commentAnonymous}
                    title="匿名评论"
                    onClick={() => setCommentAnonymous((v) => !v)}
                  >
                    <Icon name="anonymous" size={14} />
                    <span>匿名</span>
                  </button>
                  <input
                    type="text"
                    maxLength={PLAZA_COMMENT_MAX}
                    value={commentDraft}
                    onChange={(e) => {
                      commentVersion.current++;
                      setCommentDraft(e.target.value);
                    }}
                    placeholder={
                      commentAnonymous
                        ? "以匿名旅人身份评论…"
                        : "写一句温和的评论…"
                    }
                    aria-label="评论内容"
                  />
                  <button
                    type="submit"
                    className="d1-plaza-comment-send"
                    disabled={busy || !commentDraft.trim()}
                    aria-label="发送评论"
                  >
                    <Icon name="send" size={16} />
                  </button>
                </form>
              </div>
            );
          })()}
      </dialog>

      {/* 帖子举报 / 屏蔽底线菜单 */}
      <dialog
        ref={postMenuDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="post-menu-title"
      >
        <div className="d1-grabber" />
        <div className="d1-plaza-sheet-form">
          <div className="d1-plaza-sheet-head">
            <h2 id="post-menu-title" className="d1-editorial-title">
              守护广场的安静
            </h2>
            <Button
              type="button"
              variant="ghost"
              className="icon-button"
              aria-label="关闭"
              onClick={() => postMenuDialog.current?.close()}
            >
              <Icon name="close" size={18} />
            </Button>
          </div>
          <div className="d1-plaza-report-actions">
            <button
              type="button"
              className="d1-plaza-report-btn"
              onClick={async () => {
                const res = menuPostId ? await hidePost(menuPostId) : { ok: false };
                postMenuDialog.current?.close();
                showToast(res.ok ? "已隐藏这条发言" : res.error ?? "隐藏失败，请重试。");
              }}
            >
              <Icon name="anonymous" size={16} />
              <span>不再看这条发言</span>
            </button>
            <button
              type="button"
              className="d1-plaza-report-btn is-danger"
              onClick={async () => {
                const res = menuPostId
                  ? await reportPost(menuPostId, "inappropriate")
                  : { ok: false };
                postMenuDialog.current?.close();
                showToast(
                  res.ok
                    ? "已记录举报并为你隐藏该内容，感谢维护广场安静"
                    : (res.error ?? "举报提交失败"),
                );
              }}
            >
              <Icon name="flag" size={16} />
              <span>举报不当内容并隐藏</span>
            </button>
          </div>
        </div>
      </dialog>

      {/* 快捷匿名扔漂流瓶弹窗 */}
      <dialog
        ref={throwDialog}
        className="native-sheet d1-cal-sheet d1-plaza-sheet"
        aria-labelledby="quick-throw-title"
      >
        <div className="d1-grabber" />
        <form
          className="d1-plaza-sheet-form"
          onSubmit={(e) => void handleThrowSubmit(e)}
        >
          <div className="d1-plaza-sheet-head">
            <h2 id="quick-throw-title" className="d1-editorial-title">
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
              placeholder="匿名装进瓶子里，让海浪带给远方的人…"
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
      <AvatarLightbox
        target={previewAvatar}
        onClose={() => setPreviewAvatar(null)}
      />
      </div>
    </PullToRefresh>
  );
}
