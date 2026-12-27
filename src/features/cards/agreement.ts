import { useCallback, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import type { AgreementRowItem } from "../../components/agreement-todo-card";
import { invoke, requireClient } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
import { enqueueAgreementWrite } from "./agreement-queue";

export const agreementSchema = z.object({
  id: z.uuid(),
  title: z.string(),
  origin: z.enum(["card", "negotiation"]),
  created_at: z.string(),
  mine: z.boolean().nullable(),
  peer: z.boolean().nullable(),
  done: z.boolean(),
  card_id: z.uuid().nullable(),
});

// The preview and the paginated tabs share a per-account, per-row write queue.
export function useAgreementToggle(relationshipId: string) {
  const { user } = useApp();
  const cache = useQueryClient();
  const [failureAt, setFailureAt] = useState("");
  const scope = [user, relationshipId].join(":");
  const toggle = useCallback(
    async (item: AgreementRowItem) => {
      if (
        !user ||
        item.origin !== "card" ||
        !item.card_id ||
        item.mine === null
      )
        return false;
      setFailureAt("");
      const current = sessionGuard(user);
      const key = [user, relationshipId, item.origin, item.id].join(":");
      return enqueueAgreementWrite(
        key,
        async () => {
          // Recheck on dequeue: an older click may be waiting behind a slow write.
          const session = (await requireClient().auth.getSession()).data
            .session;
          if (!current() || session?.user.id !== user)
            throw Error("账号已切换，请重新打开约定。");
          await invoke(
            "wish-cards",
            {
              action: "complete",
              cardId: item.card_id,
              done: !item.mine,
            },
            user,
          );
        },
        async (failure) => {
          if (current()) setFailureAt(failure ? scope : "");
          // Refresh all three tabs, including one opened while the write was in flight.
          void cache.invalidateQueries({ queryKey: ["shared-memory", user] });
          void cache.invalidateQueries({
            queryKey: ["shared-memory-overview", user],
          });
          await Promise.all([
            cache.invalidateQueries({ queryKey: ["space-summary", user] }),
            cache.invalidateQueries({
              queryKey: ["agreements-page", user, relationshipId],
            }),
          ]);
        },
      );
    },
    [cache, relationshipId, user, scope],
  );
  return {
    toggle,
    error:
      failureAt === scope ? "更新未确认，已重新读取约定。请核对后重试。" : "",
  };
}
