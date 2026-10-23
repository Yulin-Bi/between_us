import { useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient, invoke } from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
export function LightAgreements() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const client = useQueryClient();
  const [error, setError] = useState("");
  const query = useQuery({
    queryKey: ["light-agreements", user, id],
    enabled: !demo && !!user,
    refetchInterval: 15000,
    queryFn: async () => {
      const db = requireClient();
      const [agreements, cards] = await Promise.all([
        db
          .from("lightweight_agreements")
          .select("id,card_id,title,sender_done,recipient_done")
          .eq("relationship_id", id)
          .order("created_at", { ascending: false }),
        db
          .from("relationship_wish_cards")
          .select("id,sender_id,recipient_id")
          .eq("relationship_id", id),
      ]);
      if (agreements.error || cards.error) throw Error("约定加载失败");
      return z
        .array(
          z.object({
            id: z.uuid(),
            card_id: z.uuid(),
            title: z.string(),
            sender_done: z.boolean(),
            recipient_done: z.boolean(),
          }),
        )
        .parse(agreements.data)
        .map((a) => {
          const card = cards.data?.find((c) => c.id === a.card_id);
          return {
            ...a,
            mine:
              card?.sender_id === user
                ? a.sender_done
                : card?.recipient_id === user
                  ? a.recipient_done
                  : null,
          };
        });
    },
  });
  if (demo) return null;
  return (
    <section className="agreements-page">
      <h2>从心意开始的小约定</h2>
      {query.error && <p role="alert">轻约定读取失败，请刷新重试。</p>}
      {error && <p role="alert">{error}</p>}
      {query.isLoading && <Loading label="正在读取卡片约定" />}
      {!query.isLoading && !query.error && !query.data?.length && <p>暂时没有来自卡片的约定；双方同意后会显示在这里。</p>}
      {query.data?.map((a) => (
        <article className="agreement-item" key={a.id}>
          <span className="pill">
            {a.sender_done && a.recipient_done ? "双方已完成" : "一起进行中"}
          </span>
          <p>{a.title}</p>
          <Button
            variant="outline"
            disabled={a.mine === null}
            onClick={async () => {
              if (a.mine === null) return;
              try {
                await invoke("wish-cards", {
                  action: "complete",
                  cardId: a.card_id,
                  done: !a.mine,
                });
                await client.invalidateQueries({
                  queryKey: ["light-agreements"],
                });
              } catch {
                setError("更新失败，请重试");
              }
            }}
          >
            {a.mine === null
              ? "暂时无法确认参与身份"
              : a.mine
                ? "撤销我的完成标记"
                : "我已完成"}
          </Button>
          <p className="preview-note">
            仅修改自己的完成状态；双方都完成后显示完成。
          </p>
        </article>
      ))}
    </section>
  );
}
