import { useEffect, useRef, useState } from "react";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { memoryProvider, usePreferenceState } from "./service";
import { PreferenceDeck } from "./preference-deck";
import { isCurrentUser } from "../../lib/session-boundary";
export function PreferenceOnboarding() {
  const query = usePreferenceState();
  const cache = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const { user } = useApp();
  const [notice, setNotice] = useState(false);
  // Router screens remount. Keep only this flag in the account's in-memory
  // cache so a page change cannot bring the dialog back during an outage.
  const deferredKey = ["defer-onboarding", user];
  const deferred = useQuery({
    queryKey: deferredKey,
    queryFn: skipToken,
    initialData: false,
    gcTime: Infinity,
  });
  const pending =
    !deferred.data && query.data?.onboarding_status === "pending" && !query.data.paused;
  useEffect(() => {
    if (pending && !dialog.current?.open) dialog.current?.showModal();
    else if (!pending) dialog.current?.close();
  }, [pending]);
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(false), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const skip = async () => {
    await memoryProvider(user).skipOnboarding();
    if (isCurrentUser(user)) dialog.current?.close();
  };
  if (deferred.data) {
    return notice ? (
      <div role="status" className="d1-network-banner is-online"
        style={{ position: "fixed", left: "50%", transform: "translateX(-50%)" }}>
        已暂时关闭问卷，回答可能尚未同步。请联网后在偏好设置中核对。
      </div>
    ) : null;
  }
  return (
    <dialog
      ref={dialog}
      className="native-sheet memory-onboarding"
      aria-labelledby="preference-welcome"
      onCancel={(e) => {
        e.preventDefault();
        dialog.current
          ?.querySelector<HTMLButtonElement>("[data-preference-dismiss]")
          ?.click();
      }}
    >
      <h2 id="preference-welcome">认识一下你</h2>
      {pending && query.data && (
        <PreferenceDeck
          key={user}
          data={query.data}
          onboarding
          onComplete={() => dialog.current?.close()}
          onSkip={skip}
          onDismiss={() => {
            if (!isCurrentUser(user)) return;
            dialog.current?.close();
            setNotice(true);
            cache.setQueryData(deferredKey, true);
          }}
        />
      )}
    </dialog>
  );
}
