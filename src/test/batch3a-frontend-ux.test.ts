import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  BriefEditor,
  classifyAlignError,
  resolveAlignOpenAction,
  sanitizeAlignTurnsForFollowup,
  toWireMessages,
} from "../features/negotiation/brief-editor";
import {
  BriefAlignSheet,
  type AlignChatTurn,
} from "../features/negotiation/brief-align-sheet";
import { formatGenerationError } from "../features/negotiation/pages";
import { isPendingPortrait } from "../features/memory/pages";
import { formatReviewPeriod } from "../features/reviews/pages";
import { feedbackSupportsReasons } from "../features/insights/feedback";
import { UNREAD_ADVICE_DISMISS_OPTIONS } from "../features/memo/page";
import type { MemoryItem } from "../lib/memory/types";

describe("Batch 3A — Negotiation Expression Alignment", () => {
  it("re-triggers Turn 1 on reopen when stopped/closed before first reply, and shows retry for interrupted follow-ups", () => {
    const turn1Only: AlignChatTurn[] = [
      { id: "u1", role: "user", content: "周五想早点回家休息" },
    ];
    expect(
      resolveAlignOpenAction({
        reviewing: false,
        original: "周五想早点回家休息",
        turns: turn1Only,
        alignedBrief: "周五想早点回家休息",
        lastAdoptedDraft: "",
      }),
    ).toEqual({
      kind: "retrigger_initial",
      brief: "周五想早点回家休息",
    });

    const interruptedFollowup: AlignChatTurn[] = [
      { id: "u1", role: "user", content: "周五想早点回家休息" },
      {
        id: "a1",
        role: "assistant",
        content: "帮你理顺了一版",
        draft: "这周五我想早点回去休息",
      },
      { id: "u2", role: "user", content: "语气再温和一点" },
    ];
    expect(
      resolveAlignOpenAction({
        reviewing: false,
        original: "周五想早点回家休息",
        turns: interruptedFollowup,
        alignedBrief: "周五想早点回家休息",
        lastAdoptedDraft: "",
      }),
    ).toEqual({ kind: "show_retry" });
  });

  it("syncs manually edited confirmed / 自己整理 text as the active brief when clicking 继续让 Mango 调整", () => {
    // 1. After 「自己整理」 (no prior alignment turns) with edited confirmed text
    expect(
      resolveAlignOpenAction({
        reviewing: true,
        original: "原稿内容",
        confirmed: "我自己修改后的最新确认稿",
        turns: [],
        alignedBrief: "",
        lastAdoptedDraft: "",
      }),
    ).toEqual({
      kind: "fresh",
      brief: "我自己修改后的最新确认稿",
    });

    // 2. Adopted Mango draft and did NOT manually edit -> resume existing turns
    const turnsAfterAdopt: AlignChatTurn[] = [
      { id: "u1", role: "user", content: "原稿内容" },
      {
        id: "a1",
        role: "assistant",
        content: "已整理",
        draft: "Mango 建议稿",
      },
    ];
    expect(
      resolveAlignOpenAction({
        reviewing: true,
        original: "原稿内容",
        confirmed: "Mango 建议稿",
        turns: turnsAfterAdopt,
        alignedBrief: "原稿内容",
        lastAdoptedDraft: "Mango 建议稿",
      }),
    ).toEqual({ kind: "resume" });

    // 3. Adopted Mango draft and THEN manually edited confirmed -> fresh alignment with latest edit
    expect(
      resolveAlignOpenAction({
        reviewing: true,
        original: "原稿内容",
        confirmed: "Mango 建议稿 + 我补充的周六时间",
        turns: turnsAfterAdopt,
        alignedBrief: "原稿内容",
        lastAdoptedDraft: "Mango 建议稿",
      }),
    ).toEqual({
      kind: "fresh",
      brief: "Mango 建议稿 + 我补充的周六时间",
    });
  });

  it("replaces an unanswered trailing user turn on new follow-up so [user, user] is never sent", () => {
    const failedTurns: AlignChatTurn[] = [
      { id: "u1", role: "user", content: "原稿" },
      { id: "a1", role: "assistant", content: "第一版", draft: "建议稿" },
      { id: "u2", role: "user", content: "失败的那条追问" },
    ];
    const next = sanitizeAlignTurnsForFollowup(
      failedTurns,
      "重新发一条追问",
      "u3",
    );
    expect(next.map((t) => t.role)).toEqual(["user", "assistant", "user"]);
    expect(next[2].content).toBe("重新发一条追问");

    // Defensive check in toWireMessages as well
    const collapsed = toWireMessages([
      { id: "u1", role: "user", content: "a" },
      { id: "u2", role: "user", content: "b" },
      { id: "a1", role: "assistant", content: "c", draft: "d" },
    ]);
    expect(collapsed.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(collapsed[0].content).toBe("b");
    expect(collapsed[1].content).toContain("建议表达稿：d");
  });

  it("classifies backend alignment errors accurately and triggers refresh on CONFLICT / STALE_CONTEXT", () => {
    expect(classifyAlignError(Error("CONFLICT"))).toEqual({
      message: "草稿或参考资料已有更新，已为你刷新，请核对后重试。",
      shouldRefresh: true,
    });
    expect(
      classifyAlignError(Error("想法或参考资料已变，请重新整理。")),
    ).toEqual({
      message: "想法或参考资料已变，请重新整理。",
      shouldRefresh: true,
    });
    expect(classifyAlignError(Error("STALE_CONTEXT"))).toMatchObject({
      shouldRefresh: true,
    });
    expect(classifyAlignError(Error("AI 服务繁忙，请稍后重试。"))).toEqual({
      message: "AI 服务繁忙，请稍后重试。",
      shouldRefresh: false,
    });
    expect(classifyAlignError(Error("AI_TIMEOUT"))).toEqual({
      message: "整理超时了，可以点击重试，也可以收起后自己修改。",
      shouldRefresh: false,
    });
    expect(classifyAlignError(Error("Failed to fetch"))).toEqual({
      message: "这次没能整理好，可以重试，也可以收起弹窗自己整理后提交。",
      shouldRefresh: false,
    });
    expect(classifyAlignError(Error("不可显示的服务详情"))).toEqual({
      message: "这次没能整理好，可以重试，也可以收起弹窗自己整理后提交。",
      shouldRefresh: false,
    });
  });

  it("renders referenceContext toggle and reviewing-mode 保存草稿 in BriefEditor", () => {
    const html = renderToStaticMarkup(
      createElement(BriefEditor, {
        user: "u-1",
        negotiationId: "n-1",
        topic: "周末安排",
        version: 1,
        name: "小屿",
        text: "原稿内容",
        confirmed: "整理后的确认稿",
        share: "private",
        shareable: true,
        busy: false,
        conflict: false,
        savedBrief: "原稿内容",
        onEdit: () => {},
        resolveDraft: () => {},
        run: async () => {},
      }),
    );
    expect(html).toContain("参考我的偏好与近期记录（默认开启）");
    expect(html).toContain('aria-checked="true"');
    expect(html).toContain("保存草稿");
    expect(html).toContain("确认并提交");
    expect(html).toContain("改用原稿");

    const disabledContextHtml = renderToStaticMarkup(
      createElement(BriefEditor, {
        user: "u-1",
        negotiationId: "n-1",
        topic: "周末安排",
        version: 1,
        name: "小屿",
        referenceContext: false,
        text: "原稿内容",
        share: "private",
        shareable: true,
        busy: false,
        conflict: false,
        savedBrief: "原稿内容",
        onEdit: () => {},
        resolveDraft: () => {},
        run: async () => {},
      }),
    );
    expect(disabledContextHtml).toContain(
      'aria-checked="false" aria-label="参考我的偏好与近期记录（默认开启）"',
    );
  });

  it("adjusts BriefAlignSheet placeholder for needsPublicRequest, maxLength=1200, and retryable stop notice", () => {
    // SheetModal uses createPortal(document.body); verify SSR props & sheet source contracts cleanly
    const sheetSrc = readFileSync(
      "src/features/negotiation/brief-align-sheet.tsx",
      "utf8",
    );
    expect(sheetSrc).toContain("写一句你愿意和对方商量的具体安排…");
    expect(sheetSrc).toContain("maxLength={1200}");
    expect(sheetSrc).not.toContain("maxLength={600}");
    expect(sheetSrc).toContain("stoppedNotice");
    // Ensure BriefAlignSheet accepts the new props cleanly at type level
    const el = createElement(BriefAlignSheet, {
      open: false,
      brief: "只保密不公开",
      turns: [],
      waiting: false,
      streamText: "",
      streamFinalized: false,
      streamKey: "k1",
      onRevealDone: () => {},
      error: "",
      stoppedNotice: "已暂停本次整理，可以点击重试继续，也可以补充说明后发送。",
      needsPublicRequest: true,
      canSendMore: true,
      onClose: () => {},
      onSend: () => {},
      onRetry: () => {},
      onStop: () => {},
      onAdopt: () => {},
    });
    expect(renderToStaticMarkup(el)).toBe("");
  });
});

describe("Batch 3A — Negotiation Detail & Revision Flow", () => {
  it("formats generation failures gently without ever leaking raw error or peer content", () => {
    const secret = "对方私密原因XYZ_NEVER_LEAK";
    const msg = formatGenerationError(Error(secret));
    expect(msg).not.toContain(secret);
    expect(msg).toContain("双方提交的想法已保留");

    expect(formatGenerationError(Error("建议未通过隐私检查。"))).toContain(
      "隐私核对",
    );
    expect(formatGenerationError(Error("生成超时"))).toContain("超时");
    expect(formatGenerationError(Error("AI_BUSY"))).toContain("有点忙");
    expect(formatGenerationError(Error("RATE_LIMITED"))).toContain("额度");
    expect(formatGenerationError(Error("CONFLICT"))).toContain("刷新");
  });

  it("keeps waiting peer brief + SubmittedSharing visible in v2+ COLLECTING and exposes revoke + previous proposal summary", () => {
    const src = readFileSync("src/features/negotiation/pages.tsx", "utf8");
    expect(src).toContain("调整你的完整想法（保留你仍想坚持的条件）");
    expect(src).toContain("对照上一版共同建议（第 {previousProposal.version} 版）");
    expect(src).toContain("撤回并修改我的想法");
    expect(src).toContain('await run("revoke")');
    // Waiting notice renders inside .d1-brief-stack right above .d1-brief-block + SubmittedSharing
    const stackIdx = src.indexOf("{waitingForPeerRevision && (");
    const sharingIdx = src.indexOf("<SubmittedSharing", stackIdx);
    expect(stackIdx).toBeGreaterThan(-1);
    expect(sharingIdx).toBeGreaterThan(stackIdx);
  });
});

describe("Batch 3A — Memory Pending Portraits & Replace Modal", () => {
  it("identifies pending inferred non-chat portraits accurately", () => {
    const base: MemoryItem = {
      id: "m1",
      content: "最近偏爱安静散步",
      type: "preference",
      version: 1,
      relationship_id: null,
      confirmation_state: "candidate",
      lifecycle_state: "active",
      updated_at: "2026-12-26T00:00:00Z",
      source_kind: "inferred",
      source_refs: [],
    };
    expect(isPendingPortrait(base)).toBe(true);
    expect(isPendingPortrait({ ...base, confirmation_state: "confirmed" })).toBe(
      false,
    );
    expect(isPendingPortrait({ ...base, context_tag: "chat" })).toBe(false);
    expect(isPendingPortrait({ ...base, source_kind: "user_confirmed" })).toBe(
      false,
    );
  });

  it("uses truthful replace modal copy and exposes pending portrait cues", () => {
    const detailSrc = readFileSync(
      "src/features/memory/detail-page.tsx",
      "utf8",
    );
    expect(detailSrc).toContain(
      "旧分析将被新结论替代并停用（不会保留在已归档中）",
    );
    expect(detailSrc).not.toContain("旧分析移入已归档");

    const memoryPagesSrc = readFileSync(
      "src/features/memory/pages.tsx",
      "utf8",
    );
    expect(memoryPagesSrc).toContain("pending_portrait_count");
    expect(memoryPagesSrc).toContain("条待确认");
    expect(memoryPagesSrc).toContain("确认或归档后将继续整理新记录");
    expect(memoryPagesSrc).toContain("d1-mem-tabs-3");

    const authPagesSrc = readFileSync("src/features/auth/pages.tsx", "utf8");
    expect(authPagesSrc).toContain("pending_portrait_count");
    expect(authPagesSrc).toContain("条待确认");
  });
});

describe("Batch 3A — Reviews Skipped Status & Period Label", () => {
  it("formats review period cleanly across same-year, cross-year, and same-day spans", () => {
    expect(
      formatReviewPeriod(
        "2026-12-12T04:00:00+08:00",
        "2026-12-26T04:00:00+08:00",
      ),
    ).toBe("12月12日 – 12月26日");
    expect(
      formatReviewPeriod(
        "2025-12-20T04:00:00+08:00",
        "2026-01-03T04:00:00+08:00",
      ),
    ).toBe("2025年12月20日 – 2026年1月3日");
    expect(
      formatReviewPeriod(
        "2026-12-26T01:00:00+08:00",
        "2026-12-26T20:00:00+08:00",
      ),
    ).toBe("12月26日");
    expect(formatReviewPeriod("not-a-date", "2026-12-26T00:00:00Z")).toBeUndefined();
  });

  it("handles skipped review job status and renders meta period in ReviewPostcard", () => {
    const src = readFileSync("src/features/reviews/pages.tsx", "utf8");
    expect(src).toContain('jobStatus === "skipped"');
    expect(src).toContain("meta={periodLabel}");
  });
});

describe("Batch 3A — Advice Feedback Alignment & Unread Pause Closure", () => {
  it("only enables reason chips for not_helpful so every UI tag takes effect", () => {
    expect(feedbackSupportsReasons("not_helpful")).toBe(true);
    expect(feedbackSupportsReasons("not_now")).toBe(false);
    expect(feedbackSupportsReasons("helpful")).toBe(false);
    expect(feedbackSupportsReasons(undefined)).toBe(false);
  });

  it("exposes direct unread pause/feedback options without requiring accept first", () => {
    const keys = UNREAD_ADVICE_DISMISS_OPTIONS.map((o) => o.key);
    expect(keys).toEqual(["not_now", "not_relevant", "offensive", "read_only"]);

    const notNow = UNREAD_ADVICE_DISMISS_OPTIONS.find(
      (o) => o.key === "not_now",
    );
    expect(notNow).toMatchObject({ feedback: "not_now", reason: null });

    const notRelevant = UNREAD_ADVICE_DISMISS_OPTIONS.find(
      (o) => o.key === "not_relevant",
    );
    expect(notRelevant).toMatchObject({
      feedback: "not_helpful",
      reason: "not_relevant",
    });

    const offensive = UNREAD_ADVICE_DISMISS_OPTIONS.find(
      (o) => o.key === "offensive",
    );
    expect(offensive).toMatchObject({
      feedback: "not_helpful",
      reason: "offensive",
      sensitive: true,
    });
  });
});

describe("Batch 3A — Mango Companion Cards", () => {
  it("hides 调整一下 (revise) on invitation cards in companion space while preserving accept/decline", () => {
    const src = readFileSync("src/features/cards/page.tsx", "utf8");
    expect(src).toContain("!isCompanion && reviseCard === detailCard.id");
    expect(src).toContain("{!isCompanion && (");
    expect(src).toContain("接受邀请");
    expect(src).toContain('{isCompanion ? "暂不需要" : "先婉拒"}');
  });
});
