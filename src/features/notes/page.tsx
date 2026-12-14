import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import { BrandIllustration } from "../../components/brand/assets";
import { MoodSticker, moods } from "../../components/brand/dogcat";
import { Icon } from "../../components/ui/icons";
import { NoteConflictError, useNoteActiveDays, useNotes } from "./service";
import { useSpaces } from "../spaces/service";
import { Button } from "../../components/ui/button";
import { useConfirm } from "../../components/confirmation";
import { useApp } from "../../app/provider";
import { sessionGuard } from "../../lib/session-boundary";
import { useAIPermissions } from "../insights/service";
import { recordLength, RECORD_LIMIT } from "../../lib/record-content";
import { Loading } from "../../components/ui/loading";
import { CalendarSheet } from "../../components/calendar-picker";
import {
  LongPressCard,
  RecordContextMenu,
  type ContextMenuTarget,
} from "../../components/record-context-menu";
import { dayKey } from "../reviews/dates";
import { friendlyDateLabel, groupByDate } from "../../lib/date-groups";

export function Notes() {
  const { id = "" } = useParams();
  return <SpaceNotes key={id} id={id} />;
}

function SpaceNotes({ id }: { id: string }) {
  const confirm = useConfirm();
  const { user } = useApp();
  const retry = useRef<{ content: string; mood: string; id: string } | null>(
    null,
  );
  const validId =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const permissions = useAIPermissions();
  const { spaces } = useSpaces();
  const backLabel = spaces.find((space) => space.id === id)?.name ?? "回到空间";
  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const today = dayKey(new Date());
  const [calMonth, setCalMonth] = useState(() => today.slice(0, 7));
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

  useEffect(() => {
    if (!calOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCalOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [calOpen]);

  const noteGroups = groupByDate(notes);
  const [draft, setDraft] = useState<{
    content: string;
    mood: string;
    edit?: { id: string; revision: number };
  }>({ content: "", mood: "平静" });
  const { content, mood, edit } = draft;
  const [error, setError] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const [contextMenu, setContextMenu] = useState<ContextMenuTarget | null>(
    null,
  );

  useEffect(() => {
    if (!picker) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPicker(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [picker]);

  const analysis =
    permissions.data?.find((item) => item.scope === "emotion")?.auto_enabled ??
    false;

  const cancelEdit = () => {
    setDraft({ content: "", mood: "平静" });
    setError("");
  };

  type EmotionNote = (typeof notes)[number];

  const renderEmotionCard = (note: EmotionNote, preview = false) => (
    <article className={`d1-emotion-card${preview ? " is-preview" : ""}`}>
      <div className="d1-emotion-card-body">
        <p className="d1-emotion-card-content">{note.content}</p>
        <footer className="d1-emotion-card-foot">
          <time dateTime={note.created_at}>
            {new Date(note.created_at).toLocaleTimeString("zh-CN", {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </time>
          <span aria-hidden="true">·</span>
          <span>{note.mood}</span>
        </footer>
      </div>
      <span className="d1-emotion-card-stamp" title={note.mood}>
        <MoodSticker mood={note.mood} decorative />
      </span>
    </article>
  );

  const openNoteContextMenu = (
    note: EmotionNote,
    rect: ContextMenuTarget["rect"],
  ) => {
    setContextMenu({
      id: note.id,
      rect,
      preview: renderEmotionCard(note, true),
      onEdit: () => {
        setDraft({
          content: note.content,
          mood: note.mood,
          edit: { id: note.id, revision: note.revision },
        });
        setError("");
        editor.current?.focus({ preventScroll: true });
        editor.current?.scrollIntoView({
          block: "center",
          behavior: "smooth",
        });
      },
      onDelete: () => {
        void (async () => {
          const active = sessionGuard(user);
          if (
            await confirm(
              "删除记录不代表回收已经生成的回顾。",
              "删除这篇情绪记录？",
            )
          ) {
            if (!active()) return;
            try {
              await remove(note.id);
              setDraft((current) =>
                current.edit?.id === note.id
                  ? { content: "", mood: "平静" }
                  : current,
              );
            } catch {
              setError("删除失败，请重试");
            }
          }
        })();
      },
    });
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
      <div className="prototype-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> {backLabel}
        </Link>
      </div>
      <h1>情绪海</h1>
      <form
        className="d1-journal-composer"
        onSubmit={async (e) => {
          e.preventDefault();
          if (busy) return;
          setBusy(true);
          try {
            // A lost response must not turn the same retry into another note.
            // An acknowledged save (even with identical text) starts a new action.
            if (
              !edit &&
              (retry.current?.content !== content ||
                retry.current?.mood !== mood)
            )
              retry.current = { content, mood, id: crypto.randomUUID() };
            const revision = await save(
              { content, mood },
              edit,
              retry.current?.id,
            );
            if (!edit) retry.current = null;
            setDraft((current) => {
              if (current === draft) return { content: "", mood };
              // Edits typed during this write should build on the version just saved.
              if (edit && current.edit === edit && revision != null)
                return { ...current, edit: { ...edit, revision } };
              return current;
            });
            setError("");
          } catch (e) {
            setError(
              e instanceof NoteConflictError
                ? e.message
                : "保存失败，请检查内容和所属空间。",
            );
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
        <label className="d1-journal-field">
          <span className="sr-only">此刻的想法</span>
          <textarea
            ref={editor}
            aria-label="此刻的想法"
            aria-describedby="note-length"
            required
            rows={4}
            value={content}
            onChange={(e) => {
              const text = e.target.value;
              setDraft((current) => ({ ...current, content: text }));
            }}
            placeholder="今天发生了什么？把此刻的心情写给自己……"
          />
        </label>
        <div className="d1-journal-bar">
          <div className="d1-journal-bar-left">
            <button
              className={`d1-mood-chip${picker ? " is-open" : ""}`}
              type="button"
              aria-label={"选择 Mango 表情：" + mood}
              aria-haspopup="dialog"
              aria-expanded={picker}
              onClick={() => setPicker(true)}
            >
              <MoodSticker mood={mood} decorative />
              <span>{mood}</span>
            </button>
            <small
              id="note-length"
              role="status"
              className={
                recordLength(content) > RECORD_LIMIT
                  ? "d1-journal-count is-over"
                  : "d1-journal-count"
              }
            >
              {recordLength(content)}/{RECORD_LIMIT}
            </small>
          </div>
          <div className="d1-journal-bar-right">
            {edit && (
              <button
                type="button"
                className="d1-journal-cancel"
                disabled={busy}
                onClick={cancelEdit}
              >
                取消
              </button>
            )}
            <Button
              className="d1-journal-save"
              disabled={
                busy || !content.trim() || recordLength(content) > RECORD_LIMIT
              }
            >
              {busy ? "保存中…" : edit ? "保存修改" : "保存"}
            </Button>
          </div>
        </div>
        {error && <p role="alert">{error}</p>}
      </form>

      {picker &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setPicker(false);
            }}
          >
            <div
              className="calendar-modal d1-mood-modal"
              role="dialog"
              aria-modal="true"
              aria-label="选择此刻的心情"
            >
              <header className="calendar-modal-head">
                <h3>选择此刻的心情</h3>
                <button
                  type="button"
                  className="calendar-modal-close"
                  aria-label="关闭表情选择"
                  onClick={() => setPicker(false)}
                >
                  ×
                </button>
              </header>
              <div
                className="d1-mood-modal-grid"
                role="listbox"
                aria-label="心情表情"
              >
                {Object.keys(moods).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className="d1-mood-option"
                    aria-label={m}
                    title={m}
                    aria-pressed={mood === m}
                    onClick={() => {
                      setDraft((current) => ({ ...current, mood: m }));
                      setPicker(false);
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

      <div className="section-heading">
        <h2>我的情绪记录</h2>
        <div className="heading-right-actions">
          <span>
            {hasNextPage ? `已加载 ${notes.length} 篇` : `${notes.length} 篇`}
          </span>
          <button
            type="button"
            className={`d1-icon-circle is-compact${selectedDate ? " is-active" : ""}`}
            aria-label={
              selectedDate
                ? `已筛选 ${friendlyDateLabel(selectedDate)}，点击切换日期`
                : "按日期筛选"
            }
            title={
              selectedDate ? friendlyDateLabel(selectedDate) : "按日期筛选"
            }
            onClick={() => {
              setCalMonth((selectedDate ?? today).slice(0, 7));
              setCalOpen(true);
            }}
          >
            <Icon name="calendar" size={16} />
          </button>
        </div>
      </div>

      {selectedDate && (
        <div className="d1-active-date-pill">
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
              aria-label="按日期筛选情绪记录"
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
              {noteActiveDays.error && (
                <p role="alert">
                  记录日期读取失败。
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => void noteActiveDays.refetch()}
                  >
                    重试
                  </button>
                </p>
              )}
              <CalendarSheet
                month={calMonth}
                selected={selectedDate}
                today={today}
                loading={noteActiveDays.isFetching}
                activeDays={noteActiveDays.isFetching || noteActiveDays.error ? undefined : noteActiveDays.data}
                onMonthChange={setCalMonth}
                onSelect={(day) => {
                  setSelectedDate(day);
                  setCalOpen(false);
                }}
                legend={
                  <div className="calendar-legend">
                    <span>
                      <i className="dot-record" />
                      有情绪记录的日期
                    </span>
                  </div>
                }
              />
            </div>
          </div>,
          document.body,
        )}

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

      <RecordContextMenu
        target={contextMenu}
        onClose={() => setContextMenu(null)}
      />

      <div className="d1-record-list">
        {noteGroups.map((group) => (
          <section className="date-group-section" key={group.key}>
            <div className="date-group-heading">
              <span>{group.label}</span>
            </div>
            <div className="d1-record-group-items">
              {group.items.map((note) => (
                <LongPressCard
                  key={note.id}
                  disabled={busy}
                  className={
                    contextMenu?.id === note.id ? "is-lifted" : undefined
                  }
                  onLongPress={(rect) => openNoteContextMenu(note, rect)}
                >
                  {renderEmotionCard(note)}
                </LongPressCard>
              ))}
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
            {isFetchingNextPage ? "正在加载…" : "加载更早的记录"}
          </Button>
        </div>
      )}

      <Link className="d1-compact-entry" to="/settings/reviews/emotion">
        <span className="d1-compact-entry-left">
          <Icon name="agent" size={17} />
          <strong>情绪回顾</strong>
          {!analysis && <span className="d1-compact-tag">未开启</span>}
        </span>
        <span className="d1-compact-entry-right">
          <span>查看</span>
          <Icon name="next" size={15} />
        </span>
      </Link>
    </div>
  );
}
