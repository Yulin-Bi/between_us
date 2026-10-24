import { useRef, useState } from "react";
import { BrandIllustration } from "../../components/brand/assets";
import { DogcatScene, MoodSticker, moods } from "../../components/brand/dogcat";
import { FeatureRow } from "../../components/prototype";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useNotes } from "./service";
import { useSpaces } from "../spaces/service";
import { Button } from "../../components/ui/button";
import { useConfirm } from "../../components/confirmation";
import { useAIPermissions } from "../insights/service";
import { recordLength, RECORD_LIMIT } from "../../lib/record-content";
import { Loading } from "../../components/ui/loading";
export function Notes() {
  const confirm = useConfirm();
  const { id = "" } = useParams();
  const validId = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const permissions = useAIPermissions();
  const { spaces } = useSpaces();
  const backLabel = spaces.find((space) => space.id === id)?.name ?? "回到空间";
  const { notes, save, remove, loading, error: loadError } = useNotes(id);
  const [content, setContent] = useState("");
  const [mood, setMood] = useState("平静");
  const [edit, setEdit] = useState<string>();
  const [error, setError] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const analysis =
    permissions.data?.find((item) => item.scope === "emotion")?.auto_enabled ?? false;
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
      <div className="prototype-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> {backLabel}
        </Link>

      </div>
      <div className="emotion-intro">
        <div>
          <small className="page-kicker">MY EMOTION SEA</small>
          <h2>
            把心情写成一封，
            <br />
            给自己的信。
          </h2>
          <p>情绪不用急着说清楚。</p>
        </div>
        <DogcatScene name="letter" />
      </div>
      <small className="page-kicker">PRIVATE · REFLECTION</small><h1>情绪海</h1>
      <p className="page-intro">你在这段关系里的感受，只属于自己。</p>
      <p className="privacy-footnote">
        <Icon name="lock" size={16} />
        私人分析 {analysis ? "已开启" : "未开启"} · 给对方建议 尚未开放
      </p>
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
              {recordLength(content) > RECORD_LIMIT && " · 原文已保留，请精简到 520 字后保存。"}
            </small>
            <button
              className="mood-trigger"
              type="button"
              aria-label={"选择狗猫表情：" + mood}
              aria-expanded={picker}
              aria-controls="emotion-moods"
              onClick={() => setPicker(!picker)}
            >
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
      <div className="row emotion-settings">
        <small>狗猫权限在「我的」统一设置</small>
        <Link className="text-action" to="/settings/ai">
          设置
        </Link>
      </div>
      <div className="section-heading">
        <h2>我的情绪记录</h2>
        <span>{notes.length} 篇</span>
      </div>
      {loading && <Loading label="正在读取记录" />}
      {loadError && <p role="alert">笔记读取失败，请刷新重试。</p>}
      {!loading && !loadError && !notes.length && (
        <div className="journal-empty">
          <BrandIllustration name="private-writing" />
          <h3>这里还是空的</h3>
          <p>选一个狗猫表情，把心情记下来。</p>
        </div>
      )}
      {notes.map((note) => (
        <article className="journal-entry" key={note.id}>
          <div className="row">
            <time dateTime={note.created_at}>
              {new Date(note.created_at).toLocaleDateString("zh-CN")}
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
      <div className="plain-review-hint">
        <div className="row">
          <Icon name="agent" size={19} />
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
        description="和当前关系的狗猫私人助手聊聊"
      />
    </div>
  );
}
