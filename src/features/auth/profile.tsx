import { useState, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { Button } from "../../components/ui/button";
import { AvatarImage } from "../../components/avatar-image";
import {
  AvatarLightbox,
  type AvatarPreviewTarget,
} from "../../components/avatar-lightbox";
import {
  avatarCatalog,
  avatarCategories,
  categoryOfAvatar,
  isPastLimitedAvatar,
  limitedAvatarMeta,
  type AvatarCategoryId,
} from "./avatar-catalog";
import {
  NICKNAME_MAX,
  nicknameCharCount,
  profileSchema as schema,
  fallbackProfile as fallback,
  readProfile,
} from "./profile-data";
import { forOwner, ownerSession } from "../../lib/session-boundary";
import { authErrorMessage } from "../../lib/auth-errors";

export function useProfile() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["account-profile", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      const client = requireClient();
      const { current, token } = await ownerSession(client, user);
      const { data, error } = await client.auth.getUser(token);
      if (error || !current() || data.user.id !== user)
        throw error ?? Error("账号已切换。");
      const parsedProfile = readProfile(data.user.user_metadata.zhijian_profile);
      const rawUnlocked = Array.isArray(data.user.app_metadata?.unlocked_avatars)
        ? data.user.app_metadata.unlocked_avatars.filter(
            (n: unknown): n is number => typeof n === "number" && Number.isInteger(n),
          )
        : [];
      const unlockedAvatars = isPastLimitedAvatar(parsedProfile.avatar)
        ? Array.from(new Set([...rawUnlocked, parsedProfile.avatar]))
        : rawUnlocked;
      return {
        ...parsedProfile,
        email: data.user.email ?? "",
        unlockedAvatars,
      };
    },
  });
}

export function ProfileSummaryCard() {
  const query = useProfile();
  const profile = query.data ?? fallback;
  return (
    <Link to="/settings/profile" className="profile-summary-card">
      <span className="profile-summary-avatar">
        <AvatarImage
          src={avatarCatalog[profile.avatar] ?? avatarCatalog[0]}
          size={54}
        />
      </span>
      <span className="profile-summary-details">
        <strong>{profile.nickname}</strong>
        <small>给自己的日常，留一点空间</small>
      </span>
      <span className="profile-summary-chevron" aria-hidden="true">
        查看资料
      </span>
    </Link>
  );
}

export function ProfileEditor() {
  const { user } = useApp();
  const cache = useQueryClient();
  const [draft, setDraft] = useState<typeof fallback>();
  const [selectedCategory, setSelectedCategory] =
    useState<AvatarCategoryId | null>(null);
  const [previewTarget, setPreviewTarget] =
    useState<AvatarPreviewTarget | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const saving = useRef(false);
  const query = useProfile();
  const profile = query.data ?? { ...fallback, email: "", unlockedAvatars: [] as number[] };
  const unlockedAvatars = profile.unlockedAvatars ?? [];
  const editable = draft ?? profile;
  const activeCategoryId =
    selectedCategory ?? categoryOfAvatar(editable.avatar);
  const activeCategory =
    avatarCategories.find((cat) => cat.id === activeCategoryId) ??
    avatarCategories[0];
  const disabled = busy || query.isLoading || !!query.error;

  return (
    <section className="profile-section">
      <div className="d1-profile-hero">
        <button
          type="button"
          className="cartoon-avatar d1-avatar-zoom-trigger"
          aria-label="点击放大查看当前头像"
          onClick={() =>
            setPreviewTarget({
              src: avatarCatalog[editable.avatar] ?? avatarCatalog[0],
              label: editable.nickname || profile.nickname,
              subtitle:
                avatarCategories.find((c) =>
                  c.indices.includes(editable.avatar),
                )?.label ?? "头像预览",
            })
          }
        >
          <AvatarImage
            src={avatarCatalog[editable.avatar] ?? avatarCatalog[0]}
            size={48}
            alt="已选头像"
          />
        </button>
        <div>
          <h2>{editable.nickname || profile.nickname}</h2>
          <p>
            {(
              profile as {
                email?: string;
              }
            ).email || "—"}
          </p>
        </div>
      </div>
      {query.error && (
        <p role="alert">
          资料读取失败。
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
      <form
        className="d1-profile-card"
        onSubmit={async (e) => {
          e.preventDefault();
          if (saving.current || disabled) return;
          const trimmedName = editable.nickname.trim();
          const unchangedLegacyName =
            trimmedName === profile.nickname &&
            Array.from(trimmedName).length >= 1 &&
            Array.from(trimmedName).length <= 24;
          const parsed = schema.safeParse(editable);
          const avatarCheck = schema.shape.avatar.safeParse(editable.avatar);
          if (!parsed.success && !(unchangedLegacyName && avatarCheck.success)) {
            setMessage(`昵称需为 1–${NICKNAME_MAX} 个字，请检查后保存。`);
            return;
          }
          const next = parsed.success
            ? parsed.data
            : { nickname: trimmedName, avatar: avatarCheck.data! };
          if (
            isPastLimitedAvatar(next.avatar) &&
            !unlockedAvatars.includes(next.avatar)
          ) {
            setMessage("该往期限定头像仅对已获赠用户开放，请选择其他头像。");
            return;
          }
          saving.current = true;
          setBusy(true);
          setMessage("");
          try {
            const client = requireClient();
            const { current, token } = await ownerSession(client, user);
            if (!current()) return;
            const check = await forOwner(
              client,
              user,
              client.rpc("check_nickname_available", {
                p_nickname: next.nickname,
              }),
            );
            if (!current()) return;
            if (!check.error && check.data && check.data.available === false) {
              const reason = String(check.data.reason ?? "");
              setMessage(
                reason === "TAKEN"
                  ? "这个昵称已经被别人用啦，换一个试试吧。"
                  : reason === "RESERVED"
                    ? "这个昵称为系统保留名称，请换一个。"
                    : reason === "TOO_LONG"
                      ? `昵称最多 ${NICKNAME_MAX} 个字，请精简后再保存。`
                      : "请填写有效的昵称。",
              );
              return;
            }
            // updateUser() resolves the current account under a later auth lock.
            // Use the captured token instead and never write back an old session.
            try {
              const response = await fetch(
                new URL("/auth/v1/user", import.meta.env.VITE_SUPABASE_URL),
                {
                  method: "PUT",
                  headers: {
                    "Content-Type": "application/json",
                    apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
                    Authorization: "Bearer " + token,
                  },
                  body: JSON.stringify({ data: { zhijian_profile: next } }),
                },
              );
              if (!current()) return;
              if (!response.ok) {
                const body = await response.json().catch(() => ({}));
                throw {
                  status: response.status,
                  message: body.msg ?? body.message ?? "",
                  code: body.code,
                };
              }
              if ((await response.json()).id !== user)
                throw Error("账号已切换。");
            } catch (error) {
              if (!current()) return;
              if (!(error instanceof TypeError || error instanceof SyntaxError))
                throw error;
              const { data, error: readError } =
                await client.auth.getUser(token);
              if (!current()) return;
              const saved = schema.safeParse(
                data.user?.user_metadata.zhijian_profile,
              );
              if (
                readError ||
                data.user?.id !== user ||
                !saved.success ||
                saved.data.nickname !== next.nickname ||
                saved.data.avatar !== next.avatar
              )
                throw error;
            }
            if (!current()) return;
            cache.setQueryData(["account-profile", user], {
              ...next,
              email: profile.email ?? "",
              unlockedAvatars,
            });
            setDraft(undefined);
            setMessage("资料已保存");
            void cache.invalidateQueries({ queryKey: ["member-names", user] });
            void cache.invalidateQueries({ queryKey: ["plaza-posts"] });
          } catch (error) {
            setMessage(authErrorMessage(error, "profile"));
          } finally {
            saving.current = false;
            setBusy(false);
          }
        }}
      >
        <div className="d1-profile-field">
          <div className="d1-profile-field-head">
            <label htmlFor="d1-profile-nickname">昵称</label>
            <span className="d1-profile-count">
              {nicknameCharCount(editable.nickname)}/{NICKNAME_MAX}
            </span>
          </div>
          <input
            id="d1-profile-nickname"
            aria-label="昵称"
            required
            maxLength={NICKNAME_MAX}
            value={editable.nickname}
            disabled={disabled}
            onChange={(e) =>
              setDraft({ ...editable, nickname: e.target.value })
            }
          />
        </div>
        <fieldset className="d1-avatar-picker">
          <div className="d1-avatar-picker-head">
            <legend>选一个头像</legend>
            <div
              className="d1-avatar-tabs"
              role="tablist"
              aria-label="头像风格分类"
            >
              {avatarCategories
                .filter(
                  (cat) =>
                    !cat.limited ||
                    cat.indices.some(
                      (idx) =>
                        unlockedAvatars.includes(idx) ||
                        editable.avatar === idx,
                    ),
                )
                .map((cat) => {
                const isActive = cat.id === activeCategory.id;
                const hasSelected = cat.indices.includes(editable.avatar);
                return (
                  <button
                    key={cat.id}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    className={`d1-avatar-tab${isActive ? " is-active" : ""}${cat.limited ? " is-limited" : ""}`}
                    onClick={() => setSelectedCategory(cat.id)}
                  >
                    <span>{cat.label}</span>
                    {hasSelected && !isActive && (
                      <i className="d1-avatar-tab-dot" aria-hidden="true" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
          {activeCategory.limited ? (
            <div className="d1-avatar-limited-list">
              {activeCategory.indices.map((index) => {
                const avatar = avatarCatalog[index];
                const meta = limitedAvatarMeta[index] ?? {
                  title: `限定头像 ${index + 1}`,
                  subtitle: "特别限定款",
                  tag: "限定",
                };
                const pressed = editable.avatar === index;
                const locked =
                  isPastLimitedAvatar(index) &&
                  !unlockedAvatars.includes(index);
                return (
                  <button
                    key={avatar}
                    type="button"
                    disabled={disabled || locked}
                    aria-label={
                      locked ? `头像 ${index + 1}（已绝版）` : `头像 ${index + 1}`
                    }
                    aria-pressed={pressed}
                    className={`d1-avatar-limited-card${locked ? " is-locked" : ""}`}
                    onClick={() => {
                      if (locked) return;
                      setDraft({ ...editable, avatar: index });
                    }}
                  >
                    <span className="d1-avatar-limited-thumb">
                      <AvatarImage src={avatar} size={56} />
                    </span>
                    <span className="d1-avatar-limited-copy">
                      <span className="d1-avatar-limited-title-row">
                        <strong>{meta.title}</strong>
                        <span className="d1-avatar-limited-badge">
                          {meta.tag}
                        </span>
                      </span>
                      <small>{meta.subtitle}</small>
                    </span>
                    <span
                      className="d1-avatar-limited-check"
                      aria-hidden="true"
                    >
                      {locked ? "已绝版" : pressed ? "已选" : "选用"}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="d1-avatar-grid">
              {activeCategory.indices.map((index) => {
                const avatar = avatarCatalog[index];
                return (
                  <button
                    key={avatar}
                    type="button"
                    disabled={disabled}
                    aria-label={`头像 ${index + 1}`}
                    aria-pressed={editable.avatar === index}
                    onClick={() => setDraft({ ...editable, avatar: index })}
                  >
                    <AvatarImage src={avatar} size={48} />
                  </button>
                );
              })}
            </div>
          )}
        </fieldset>
        <Button className="d1-profile-save" disabled={disabled} loading={busy}>
          保存资料
        </Button>
      </form>
      {message && (
        <p className="d1-profile-toast" role="status">
          {message}
        </p>
      )}
      <AvatarLightbox
        target={previewTarget}
        onClose={() => setPreviewTarget(null)}
      />
    </section>
  );
}
