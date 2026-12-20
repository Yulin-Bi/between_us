import { useState } from "react";
import { Button } from "../../components/ui/button";
import type { ContributionVersion } from "./schema";

export type ShareKind = "private" | "confirmed" | "original";
type VisibleKind = Exclude<ShareKind, "private">;
type Texts = { confirmed: string; original?: string | null };

export function isDistinct({ confirmed, original }: Texts) {
  return !!original?.trim() && original.trim() !== confirmed.trim();
}

function SharePreview({
  texts,
  name,
  kind,
  onChoose,
  disabled,
}: {
  texts: Texts;
  name: string;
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
      <p className="brief-caption">{name}将看到以下内容</p>
      <div className="brief-copy" tabIndex={0}>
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
}: {
  label: string;
  active: boolean;
  disabled: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="d1-brief-share-bar">
      <span>{label}</span>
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
    <>
      <VisibilitySwitch
        active={kind !== "private"}
        disabled={disabled}
        label={`提交后允许${name}查看${isDistinct(texts) ? "一份稿件" : "这段话"}`}
        onToggle={() => choose(kind === "private" ? "confirmed" : "private")}
      />
      {kind !== "private" && (
        <SharePreview
          name={name}
          kind={kind}
          texts={texts}
          disabled={disabled}
          onChoose={choose}
        />
      )}
    </>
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
        onToggle={() => {
          if (kind === "private") setPreview(preview ? null : "confirmed");
          else {
            setPreview(null);
            void save("private");
          }
        }}
      />
      {distinct && kind !== "private" && !preview && (
        <button
          className="brief-text-action"
          disabled={disabled}
          type="button"
          onClick={() =>
            setPreview(kind === "original" ? "confirmed" : "original")
          }
        >
          更换分享版本
        </button>
      )}
      {preview && (
        <div className="brief-change">
          <SharePreview
            name={name}
            kind={preview}
            texts={texts}
            disabled={disabled}
            onChoose={setPreview}
          />
          <div className="d1-step-btn-row">
            <Button
              type="button"
              variant="outline"
              disabled={disabled}
              onClick={() => setPreview(null)}
            >
              取消
            </Button>
            <Button
              type="button"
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
          <details key={version} open={index === 0}>
            <summary>第 {version} 版</summary>
            {distinct && (
              <>
                <h3>原稿</h3>
                <p className="brief-copy">{original_brief}</p>
              </>
            )}
            <h3>
              {original_brief
                ? distinct
                  ? "确认稿"
                  : "原稿与确认稿相同"
                : "当时保存的想法"}
            </h3>
            <p className="brief-copy">{brief}</p>
          </details>
        );
      })}
    </div>
  );
}
