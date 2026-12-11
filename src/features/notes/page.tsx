import { useRef, useState } from "react";
import { BrandIllustration } from "../../components/brand/assets";
import { DogcatScene, MoodSticker, moods } from "../../components/brand/dogcat";
import { FeatureRow, PageHeader } from "../../components/page-primitives";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useNoteActiveDays, useNotes } from "./service";
import { useSpaces } from "../spaces/service";
import { Button } from "../../components/ui/button";
import { useConfirm } from "../../components/confirmation";
import { useAIPermissions } from "../insights/service";
import { recordLength, RECORD_LIMIT } from "../../lib/record-content";
import { friendlyDateLabel, groupByDate } from "../../lib/date-groups";
import { DateFilterButton } from "../../components/calendar-picker";
import { Loading } from "../../components/ui/loading";
export function Notes() {
  const confirm = useConfirm();
  const { id = "" } = useParams();
  const validId =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const permissions = useAIPermissions();
  const { spaces } = useSpaces();
  const backLabel = spaces.find((space) => space.id === id)?.name ?? "回到空间";
  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const [calMonth, setCalMonth] = useState("");
  const [calOpen, setCalOpen] = useState(false);
  const {
    notes,
    save,
    remove,
    loading,
    error: loadError,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  } = useNotes(id, selectedDate);
  const noteActiveDays = useNoteActiveDays(id, calMonth, calOpen);
  const noteGroups = groupByDate(notes);
  const [content, setContent] = useState("");
  const [mood, setMood] = useState("平静");
  const [edit, setEdit] = useState<string>();
  const [error, setError] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const analysis =
    permissions.data?.find((item) => item.scope === "emotion")?.auto_enabled ??
    false;
  const cancelEdit = () => {
    setEdit(undefined);
    setContent("");
    setMood("平静");
    setError("");
  };
  if (!validId)
    return (
      <div className="journal-page">
        <div role="alert">
          空间不存在或链接无效。
          <Link className="back" to="/spaces">
            返回关系空间
          </Link>
        </div>
      </div>
    );
  return (
    <div className="journal-page">
      <PageHeader
        back={"/spaces/" + id}
        backLabel={backLabel}
       
        kicker="PRIVATE · REFLECTION"
        title="情绪海"
        intro="你在这段关系里的感受，只属于自己。"
      />
      <div className="emotion-intro">
        <div>
          <small>写给自己的话</small>
          <h2>
            把心情写成一封，
            <br />
            给自己的信。
          </h2>
          <p>情绪不用急着说清楚。</p>
        </div>
        <DogcatScene name="letter" />
      </div>
      <div className="section-heading">
        <h2>写一段心情</h2>
      </div>
      <form
        className="journal-editor form"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            await save({ content, mood }, edit);
            setContent("");
            setEdit(undefined);
            setError("");
          } catch {
            setError("保存失败，请检查内容和所属空间。");
          } finally {
            setBusy(false);
          }
        }}
      >
        {edit && (
          <p role="status" className="editing-notice">
            正在修改记录，保存后替换原文。
          </p>
        )}
        <div className="editor-input">
          <label>
            <span className="sr-only">此刻的想法</span>
            <textarea
              ref={editor}
              aria-label="此刻的想法"
              aria-describedby="note-length"
              required
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="今天发生了什么？你想说些什么……"
            />
          </label>
          <div className="editor-foot">
            <small id="note-length" role="status">
              {recordLength(content)} / {RECORD_LIMIT} 字
              {recordLength(content) > RECORD_LIMIT &&
                " · 原文已保留，请精简到 520 字后保存。"}
            </small>
            <button
              className="mood-trigger"
              type="button"
              aria-label={"选择 Mango 表情：" + mood}
              aria-expanded={picker}
              aria-controls="emotion-moods"
              onClick={() => setPicker(!picker)}
            >
              <span className="mood-trigger-label">
                心情 · {mood}
              </span>
              <MoodSticker mood={mood} decorative />
            </button>
          </div>
        </div>
        {picker && (
          <fieldset className="mood-picker" id="emotion-moods">
            <legend>选择心情</legend>
            <div>
              {Object.keys(moods).map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-label={m}
                  title={m}
                  aria-pressed={mood === m}
                  onClick={() => {
                    setMood(m);
                    setPicker(false);
                  }}
                >
                  <MoodSticker mood={m} decorative />
                  <span>{m}</span>
                </button>
              ))}
            </div>
          </fieldset>
        )}
        <div className="row">
          <Button disabled={busy || recordLength(content) > RECORD_LIMIT}>
            <Icon name="notes" size={16} />
            {edit ? "保存修改" : "保存给自己"}
          </Button>
          {edit && (
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={cancelEdit}
            >
              取消修改
            </Button>
          )}
        </div>
        {error && <p role="alert">{error}</p>}
      </form>
      <div className="section-heading">
        <h2>我的情绪记录</h2>
        <div className="heading-right-actions">
          <DateFilterButton
            value={selectedDate}
            onChange={setSelectedDate}
            activeDays={noteActiveDays.data}
            loadingDays={noteActiveDays.isLoading}
            daysError={noteActiveDays.error}
            onRetryDays={() => void noteActiveDays.refetch()}
            onMonthChange={setCalMonth}
            onOpenChange={setCalOpen}
          />
          <span>
            {hasNextPage ? `已加载 ${notes.length} 篇` : `${notes.length} 篇`}
          </span>
        </div>
      </div>
      {loading && <Loading label="正在读取记录" />}
      {loadError && <p role="alert">笔记读取失败，请刷新重试。</p>}
      {!loading && !loadError && !notes.length && (
        <div className="journal-empty">
          <BrandIllustration name="private-writing" />
          <h3>
            {selectedDate
              ? `${friendlyDateLabel(selectedDate)}没有情绪记录`
              : "这里还是空的"}
          </h3>
          <p>
            {selectedDate
              ? "可以点开日历换其他带小圆点的日期，或查看全部。"
              : "选一个 Mango 表情，把心情记下来。"}
          </p>
        </div>
      )}
      {noteGroups.map((group) => (
        <section className="date-group-section" key={group.key}>
          <div className="date-group-heading">
            <span>{group.label}</span>
          </div>
          {group.items.map((note) => (
            <article className="journal-entry" key={note.id}>
              <div className="row">
                <time dateTime={note.created_at}>
                  {new Date(note.created_at).toLocaleTimeString("zh-CN", {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </time>
              </div>
              <p>{note.content}</p>
              <div className="dc-entry-bottom">
                <Button
                  variant="ghost"
                  onClick={() => {
                    setContent(note.content);
                    setMood(note.mood);
                    setEdit(note.id);
                    setError("");
                    editor.current?.focus({ preventScroll: true });
                    editor.current?.scrollIntoView({
                      block: "center",
                      behavior: "instant",
                    });
                  }}
                >
                  编辑
                </Button>
                <Button
                  variant="ghost"
                  onClick={async () => {
                    if (
                      await confirm(
                        "删除记录不代表回收已经生成的回顾。",
                        "删除这篇情绪记录？",
                      )
                    )
                      try {
                        await remove(note.id);
                        if (edit === note.id) cancelEdit();
                      } catch {
                        setError("删除失败，请重试");
                      }
                  }}
                >
                  <Icon name="trash" size={16} />
                  删除
                </Button>
                <span className="dc-mood-stamp" title={note.mood}>
                  <MoodSticker mood={note.mood} />
                </span>
              </div>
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
            {isFetchingNextPage ? "正在加载…" : "加载更早的记录"}
          </Button>
        </div>
      )}
      <div className="plain-review-hint">
        <div className="row">
          <Icon name="agent" size={20} />
          <strong>情绪回顾</strong>
          {!analysis && <span className="pill muted">未开启</span>}
        </div>
        <p className="card-caption">
          只在获得的权限范围内整理记录，不会直接向对方发送原文。
        </p>
        <Link className="text-action" to="/settings/reviews/emotion">
          看看近期回顾 <Icon name="next" size={16} />
        </Link>
      </div>
      <FeatureRow
        to={"/spaces/" + id + "/assistant"}
        icon="discuss"
        title="想多聊一点？"
        description="和当前关系的 Mango 私人助手聊聊"
      />
    </div>
  );
}
