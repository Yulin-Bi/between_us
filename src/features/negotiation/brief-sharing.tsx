import { useState, type ReactNode } from "react";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import type { ContributionVersion } from "./schema";

export type ShareKind = "private" | "confirmed" | "original";
type VisibleKind = Exclude<ShareKind, "private">;
type Texts = { confirmed: string; original?: string | null };

export function isDistinct({ confirmed, original }: Texts) {
  return !!original?.trim() && original.trim() !== confirmed.trim();
}

function SharePreview({
  texts,
  kind,
  onChoose,
  disabled,
}: {
  texts: Texts;
  kind: VisibleKind;
  onChoose: (kind: VisibleKind) => void;
  disabled: boolean;
}) {
  const distinct = isDistinct(texts);
  return (
    <div className="brief-preview">
      {distinct && (
        <div className="brief-options" role="group" aria-label="选择分享版本">
          {(["confirmed", "original"] as const).map((option) => (
            <button
              type="button"
              key={option}
              disabled={disabled}
              aria-pressed={kind === option}
              onClick={() => onChoose(option)}
            >
              {option === "original" ? "分享原稿" : "分享确认稿"}
            </button>
          ))}
        </div>
      )}
      <div className="brief-copy d1-brief-preview-quote" tabIndex={0}>
        {kind === "original" && distinct ? texts.original : texts.confirmed}
      </div>
    </div>
  );
}

function VisibilitySwitch({
  label,
  active,
  disabled,
  onToggle,
  extra,
}: {
  label: string;
  active: boolean;
  disabled: boolean;
  onToggle: () => void;
  extra?: ReactNode;
}) {
  return (
    <div className="d1-brief-share-bar">
      <span className="d1-brief-share-label">{label}</span>
      <div className="d1-brief-share-controls">
        {extra}
        <button
          type="button"
          role="switch"
          aria-checked={active}
          aria-label={label}
          className={`d1-ios-switch is-sm${active ? " is-on" : ""}`}
          disabled={disabled}
          onClick={onToggle}
        >
          <span className="d1-ios-switch-thumb" />
        </button>
      </div>
    </div>
  );
}

type ShareProps = {
  name: string;
  kind: ShareKind;
  texts: Texts;
  disabled: boolean;
};

export function DraftSharing({
  name,
  kind,
  texts,
  disabled,
  choose,
}: ShareProps & {
  choose: (kind: ShareKind) => void;
}) {
  return (
    <div className="d1-brief-share-card">
      <VisibilitySwitch
        active={kind !== "private"}
        disabled={disabled}
        label={`提交后允许${name}查看${isDistinct(texts) ? "一份稿件" : "这段话"}`}
        onToggle={() => choose(kind === "private" ? "confirmed" : "private")}
      />
      {kind !== "private" && (
        <SharePreview
          kind={kind}
          texts={texts}
          disabled={disabled}
          onChoose={choose}
        />
      )}
    </div>
  );
}

// A submitted contribution has a live audience. Previewing another version
// never changes the previously granted visibility until the owner confirms.
export function SubmittedSharing({
  name,
  kind,
  texts,
  disabled,
  save,
}: ShareProps & {
  save: (kind: ShareKind) => Promise<void>;
}) {
  const [preview, setPreview] = useState<VisibleKind | null>(null);
  const distinct = isDistinct(texts);
  return (
    <>
      <VisibilitySwitch
        active={kind !== "private"}
        disabled={disabled}
        label={
          distinct
            ? kind === "private"
              ? `允许${name}查看一份稿件`
              : `${name}可查看${kind === "original" ? "原稿" : "确认稿"}`
            : `允许${name}查看这段话`
        }
        extra={
          distinct && kind !== "private" && !preview ? (
            <button
              className="d1-brief-switch-chip"
              disabled={disabled}
              type="button"
              onClick={() =>
                setPreview(kind === "original" ? "confirmed" : "original")
              }
            >
              更换分享版本
            </button>
          ) : null
        }
        onToggle={() => {
          if (kind === "private") setPreview(preview ? null : "confirmed");
          else {
            setPreview(null);
            void save("private");
          }
        }}
      />
      {preview && (
        <div className="brief-change">
          <SharePreview
            kind={preview}
            texts={texts}
            disabled={disabled}
            onChoose={setPreview}
          />
          <div className="d1-step-btn-row is-compact">
            <Button
              type="button"
              variant="outline"
              className="d1-step-outline-btn"
              disabled={disabled}
              onClick={() => setPreview(null)}
            >
              取消
            </Button>
            <Button
              type="button"
              className="d1-step-primary-btn"
              disabled={disabled || preview === kind}
              onClick={() => {
                setPreview(null);
                void save(preview);
              }}
            >
              确认分享
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

export function BriefHistory({
  versions,
}: {
  versions: ContributionVersion[];
}) {
  return (
    <div className="brief-history">
      {versions.map(({ version, brief, original_brief }, index) => {
        const distinct = isDistinct({
          confirmed: brief,
          original: original_brief,
        });
        return (
          <details key={version} open={index === 0} className="d1-history-card">
            <summary className="d1-history-summary">
              <span className="d1-history-ver">第 {version} 版</span>
              <span className="d1-history-summary-right">
                {distinct && <span className="d1-history-meta">含原稿</span>}
                <Icon name="next" size={14} className="d1-brief-chevron" />
              </span>
            </summary>
            <div className="d1-history-body">
              {distinct ? (
                <>
                  <div className="d1-history-edition is-confirmed">
                    <span className="d1-history-pill is-confirmed">确认稿</span>
                    <p className="brief-copy">{brief}</p>
                  </div>
                  <div className="d1-history-edition">
                    <span className="d1-history-pill">原稿</span>
                    <p className="brief-copy">{original_brief}</p>
                  </div>
                </>
              ) : (
                <div className="d1-history-edition">
                  {!original_brief && (
                    <span className="d1-history-pill">当时保存的想法</span>
                  )}
                  <p className="brief-copy">{brief}</p>
                </div>
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}
