import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { useSpaces } from "../spaces/service";
import { DogcatScene } from "../../components/brand/dogcat";
import { BrandIllustration } from "../../components/brand/assets";
import { PageIntro } from "../../components/page-primitives";
import { Loading } from "../../components/ui/loading";
import { splitInviteMeta } from "./postcard";
const PAGE_SIZE = 30;
const agreementSchema = z.object({
  id: z.uuid(),
  title: z.string(),
  origin: z.enum(["decision", "card", "negotiation"]),
  created_at: z.string(),
  mine: z.boolean().nullable(),
  peer: z.boolean().nullable(),
  done: z.boolean(),
  card_id: z.uuid().nullable(),
});
const pageSchema = z.object({
  items: z.array(agreementSchema),
  counts: z.object({ ongoing: z.number(), done: z.number() }).nullable(),
});
type Agreement = z.infer<typeof agreementSchema>;
type Filter = "ongoing" | "done" | "all";
type Cursor = Pick<Agreement, "created_at" | "origin" | "id">;
const filters: [Filter, string][] = [
  ["ongoing", "进行中"],
  ["done", "已完成"],
  ["all", "全部"],
];
export function AgreementsPage() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const { spaces } = useSpaces();
  const isCompanion = !!spaces.find((s) => s.id === id)?.is_companion;
  const cache = useQueryClient();
  const [filter, setFilter] = useState<Filter>("ongoing");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const query = useInfiniteQuery({
    queryKey: ["agreements-page", user, id, filter],
    enabled: !!user && !!id,
    staleTime: 60_000,
    refetchInterval: 60_000,
    initialPageParam: undefined as Cursor | undefined,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await requireClient().rpc("list_relationship_agreements", {
        p_relationship: id,
        p_filter: filter,
        p_before_at: pageParam?.created_at,
        p_before_origin: pageParam?.origin,
        p_before_id: pageParam?.id,
        p_limit: PAGE_SIZE + 1,
      });
      if (error) throw Error("约定读取失败，请重试。");
      const { items, counts } = pageSchema.parse(data);
      const visible = items.slice(0, PAGE_SIZE);
      const last = visible.at(-1);
      return {
        items: visible,
        counts,
        next: items.length > PAGE_SIZE && last
          ? { created_at: last.created_at, origin: last.origin, id: last.id }
          : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
  const counts = query.data?.pages[0]?.counts;
  const visible = query.data?.pages.flatMap((page) => page.items) ?? [];
  async function toggle(agreement: Agreement) {
    if (agreement.mine === null) return;
    setBusy(true);
    setError("");
    try {
      if (agreement.origin === "card")
        await invoke("wish-cards", {
          action: "complete",
          cardId: agreement.card_id,
          done: !agreement.mine,
        });
      else
        await invoke("negotiation", {
          action: "task",
          taskId: agreement.id,
          status: agreement.mine ? "open" : "done",
        });
      await cache.invalidateQueries({ queryKey: ["agreements-page"] });
      await cache.invalidateQueries({ queryKey: ["space-summary"] });
      await cache.invalidateQueries({ queryKey: ["shared-memory"] });
      await cache.invalidateQueries({ queryKey: ["shared-memory-overview"] });
    } catch (e) {
      setError(e instanceof Error ? e.message : "更新失败，请重试。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="agreements-page">
      <PageIntro
        kicker="OUR LITTLE PLANS"
        title={isCompanion ? "一起决定" : "我们的约定"}
        description={
          isCompanion
            ? "和 Mango 互相发出的小邀请，都会留在这里陪你完成。"
            : "来自双方同意的小邀请，以及正式协商确认的方案。"
        }
        to={"/spaces/" + id}
        back="回到空间"
      />
      <div className="agreement-hero">
        <div>
          <small className="page-kicker">THE DAYS AHEAD</small>
          <h3>
            {query.isLoading
              ? "正在读取"
              : query.error
                ? "概览暂不可用"
                : `${counts?.ongoing ?? "—"} 件事情`}
            <br />
            正在慢慢实现
          </h3>
          <p>把计划变成生活里的小小行动。</p>
        </div>
        <DogcatScene name="agreements" />
      </div>
      <div className="agreement-stats">
        <div>
          <strong>{counts?.ongoing ?? "—"}</strong>
          <small>进行中</small>
        </div>
        <div>
          <strong>
            {counts?.done ?? "—"}
          </strong>
          <small>已完成</small>
        </div>
      </div>
      <div className="section-heading">
        <h2>一起完成</h2>
        <small>{isCompanion ? "完成后直接勾选即可" : "状态以双方确认规则为准"}</small>
      </div>
      <div className="segmented">
        {filters.map(([value, label]) => (
          <button
            key={value}
            aria-pressed={value === filter}
            onClick={() => setFilter(value)}
          >
            {label}
          </button>
        ))}
      </div>
      {query.isLoading && <Loading label="正在读取约定" />}
      {query.error && (
        <p role="alert">
          {query.error.message}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {!query.isLoading && !query.error && !visible.length && (
        <div className="empty">
          <BrandIllustration name="shared-plans" />
          <h3>暂时没有这类约定</h3>
          <p>
            {isCompanion
              ? "向 Mango 发出小邀请，或接受 Mango 的邀请后，都会出现在这里；心里话不会进入约定。"
              : "双方同意的小邀请和协商提案会逐渐出现在这里；心里话不会进入约定。"}
          </p>
        </div>
      )}
      {!!visible.length && (
        <div className="agreement-list-card">
          {visible.map((agreement) => (
            <div className="agreement-item checkbox" key={`${agreement.origin}:${agreement.id}`}>
              {agreement.origin === "negotiation" ? (
                <span className="grow">
                  <strong>{agreement.title}</strong>
                  <span className="agreement-meta">
                    <span className="pill">协商</span>
                    <span className="pill">双方已确认</span>
                  </span>
                </span>
              ) : (
                <>
                  <input
                    className="checkbtn"
                    type="checkbox"
                    checked={agreement.mine ?? false}
                    disabled={busy || agreement.mine === null}
                    aria-label={"标记自己的完成状态：" + agreement.title}
                    onChange={() => void toggle(agreement)}
                  />
                  <span className="grow">
                    <strong className={agreement.done ? "is-complete" : ""}>
                      {agreement.origin === "card"
                        ? splitInviteMeta(agreement.title).text
                        : agreement.title}
                    </strong>
                    <span className="agreement-meta">
                      <span
                        className={
                          "pill" + (agreement.origin === "card" ? " blue" : "")
                        }
                      >
                        {agreement.origin === "card" ? "小邀请" : "协商提案"}
                      </span>
                      {agreement.mine === null ? (
                        <span className="pill muted">身份待确认</span>
                      ) : agreement.origin === "card" && !isCompanion ? (
                        <>
                          <span
                            className={
                              "pill" + (agreement.mine ? "" : " muted")
                            }
                          >
                            你 · {agreement.mine ? "已完成" : "未完成"}
                          </span>
                          <span
                            className={
                              "pill" + (agreement.peer ? "" : " muted")
                            }
                          >
                            对方 · {agreement.peer ? "已完成" : "未完成"}
                          </span>
                        </>
                      ) : (
                        <span
                          className={"pill" + (agreement.done ? "" : " muted")}
                        >
                          {agreement.done ? "已完成" : "进行中"}
                        </span>
                      )}
                    </span>
                  </span>
                </>
              )}
            </div>
          ))}
        </div>
      )}
      {query.hasNextPage && (
        <button
          type="button"
          className="text-action"
          disabled={query.isFetching}
          onClick={() => void query.fetchNextPage()}
        >
          {query.isFetchingNextPage ? "正在读取…" : "加载更多约定"}
        </button>
      )}
      <div className="card about-completion">
        <h3>关于完成状态</h3>
        <p>
          {isCompanion
            ? "向 Mango 发出或接受小邀请后，会作为小约定留在这里，完成后直接勾选即可。"
            : "小邀请需要两个人分别标记完成；协商方案经双方同意后，会作为已达成的约定留在这里。"}
          {""}
        </p>
      </div>
      <div className="space-management-links">
        <Link className="button outline" to={"/spaces/" + id + "/cards"}>
          去心意卡
        </Link>
        {!isCompanion && (
          <Link className="button outline" to={"/spaces/" + id + "/negotiations"}>
            去一起商量
          </Link>
        )}
      </div>
    </div>
  );
}
