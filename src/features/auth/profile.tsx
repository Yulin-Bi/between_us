import { useState, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Link } from "react-router-dom";
import { avatarCatalog } from "./avatar-catalog";
import {
  profileSchema as schema,
  fallbackProfile as fallback,
  readProfile,
} from "./profile-data";
import { authErrorMessage } from "../../lib/auth-errors";
export function useProfile() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["account-profile", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      const { data, error } = await requireClient().auth.getUser();
      if (error) throw error;
      return {
        ...readProfile(data.user.user_metadata.zhijian_profile),
        email: data.user.email ?? "",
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
        <img
          src={avatarCatalog[profile.avatar]}
          alt=""
          width={64}
          height={64}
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
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const saving = useRef(false);
  const query = useProfile();
  const profile = query.data ?? fallback;
  const editable = draft ?? profile;
  const disabled = busy || query.isLoading || !!query.error;
  return (
    <section className="profile-section">
      <div className="profile-summary">
        <span className="cartoon-avatar">
          <img
            src={avatarCatalog[editable.avatar]}
            width={64}
            height={64}
            alt="已选头像"
          />
        </span>
        <div>
          <h2>{profile.nickname}</h2>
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
        className="form profile-editor"
        onSubmit={async (e) => {
          e.preventDefault();
          if (saving.current || disabled) return;
          const parsed = schema.safeParse(editable);
          if (!parsed.success) {
            setMessage("昵称需为 1–24 个字符，请检查后保存。");
            return;
          }
          saving.current = true;
          setBusy(true);
          setMessage("");
          const next = parsed.data;
          try {
            {
              const client = requireClient();
              const { error } = await client.auth.updateUser({
                data: { zhijian_profile: next },
              });
              if (error) {
                if (
                  error.status !== 0 &&
                  !/network|fetch|timeout/i.test(error.message)
                )
                  throw error;
                // If the response was lost after commit, confirm with a read rather than replaying the write.
                const { data, error: readError } = await client.auth.getUser();
                const saved = schema.safeParse(
                  data.user?.user_metadata.zhijian_profile,
                );
                if (
                  readError ||
                  !saved.success ||
                  saved.data.nickname !== next.nickname ||
                  saved.data.avatar !== next.avatar
                )
                  throw error;
              }
            }
            cache.setQueryData(["account-profile", user], {
              ...next,
              email:
                (
                  profile as {
                    email?: string;
                  }
                ).email ?? "",
            });
            setDraft(undefined);
            setMessage("资料已保存");
            void cache.invalidateQueries({ queryKey: ["member-names", user] });
          } catch (error) {
            setMessage(authErrorMessage(error, "profile"));
          } finally {
            saving.current = false;
            setBusy(false);
          }
        }}
      >
        <label>
          昵称
          <input
            aria-label="昵称"
            required
            maxLength={24}
            value={editable.nickname}
            disabled={disabled}
            onChange={(e) =>
              setDraft({ ...editable, nickname: e.target.value })
            }
          />
        </label>
        <fieldset className="avatar-picker">
          <legend>选一个头像</legend>
          {avatarCatalog.map((avatar, index) => (
            <button
              key={avatar}
              type="button"
              disabled={disabled}
              aria-label={`头像 ${index + 1}`}
              aria-pressed={editable.avatar === index}
              onClick={() => setDraft({ ...editable, avatar: index })}
            >
              <img src={avatar} alt="" width={55} height={55} />
            </button>
          ))}
        </fieldset>
        <Button className="profile-save-button" disabled={disabled}>
          保存资料
        </Button>
      </form>
      {message && <p role="status">{message}</p>}
    </section>
  );
}
