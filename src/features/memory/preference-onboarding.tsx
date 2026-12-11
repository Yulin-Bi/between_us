import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { memoryProvider, usePersonalMemory } from "./service";
import { PreferenceDeck } from "./preference-deck";
export function PreferenceOnboarding() {
  const query = usePersonalMemory();
  const cache = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const { user } = useApp();
  const pending =
    query.data?.onboarding_status === "pending" && !query.data.paused;
  useEffect(() => {
    if (pending && !dialog.current?.open) dialog.current?.showModal();
    else if (!pending) dialog.current?.close();
  }, [pending]);
  const skip = async () => {
    await memoryProvider().skipOnboarding();
    await cache.invalidateQueries({ queryKey: ["personal-memory"] });
  };
  return (
    <dialog
      ref={dialog}
      className="native-sheet memory-onboarding"
      aria-labelledby="preference-welcome"
      onCancel={(e) => {
        e.preventDefault();
        dialog.current
          ?.querySelector<HTMLButtonElement>("[data-preference-skip]")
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
        />
      )}
    </dialog>
  );
}
