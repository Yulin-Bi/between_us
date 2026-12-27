import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { Provider } from "../app/provider";
import * as api from "../lib/api";
import { parseChatInsight } from "../lib/agent-client";
import {
  AssistantDraftSlips,
  AssistantThoughtBlock,
  isVisibleDraft,
} from "../features/assistant/chat/insight-panel";
import {
  ProposalHistoryComparison,
  proposalVersionTag,
  type ProposalSummaryItem,
  type ProposalVoteItem,
} from "../features/negotiation/pages";
import { deleteAdvicePlaybookRule } from "../features/insights/advice";
import { AdvicePlaybookSummary } from "../features/insights/feedback";
import {
  MangoCareSetting,
  parseMangoCareEnabled,
} from "../features/auth/ai-settings";

function renderWithProviders(element: React.ReactElement, client = new QueryClient()) {
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      createElement(
        MemoryRouter,
        {},
        createElement(Provider, { children: element }),
      ),
    ),
  );
}

describe("P1-D Feature 1 — Chat draft confirmation cards (memo & todo_complete)", () => {
  it("parses memo and todo_complete drafts cleanly and rejects malformed payloads", () => {
    const parsed = parseChatInsight({
      toolCalls: [
        { tool: "draft_new_memo", kind: "memo" },
        { tool: "draft_complete_todo", kind: "todo_complete" },
      ],
      draftActions: [
        {
          kind: "memo",
          title: "傍晚散步吹风很舒服",
          detail: "",
          requires_confirmation: true,
        },
        {
          kind: "memo",
          title: "",
          detail: "只填了正文的随记预览",
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "去寄快递",
          detail: "",
          done: true,
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "整理书桌",
          detail: "",
          done: false,
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "默认完成态的待办",
          detail: "",
          requires_confirmation: true,
        },
        // Invalid drafts that must be dropped:
        {
          kind: "memo",
          title: "未要求确认",
          detail: "",
          requires_confirmation: false,
        },
        {
          kind: "memo",
          title: "   ",
          detail: "   ",
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "非法 done 字段",
          detail: "",
          done: "true",
          requires_confirmation: true,
        },
      ],
    });

    expect(parsed).toBeDefined();
    expect(parsed?.draftActions).toHaveLength(5);
    expect(parsed?.draftActions.map((d) => d.kind)).toEqual([
      "memo",
      "memo",
      "todo_complete",
      "todo_complete",
      "todo_complete",
    ]);
    expect(parsed?.draftActions[2].done).toBe(true);
    expect(parsed?.draftActions[3].done).toBe(false);
    expect(parsed?.draftActions[4].done).toBeUndefined();

    // Draft tools alone should never show up as fake lookup sources in thought trace
    expect(
      renderToStaticMarkup(
        createElement(AssistantThoughtBlock, { insight: parsed! }),
      ),
    ).toBe("");
  });

  it("shows memo and todo_complete drafts in both couple spaces and companion/solo spaces", () => {
    const memo = {
      kind: "memo" as const,
      title: "记下一段小灵感",
      detail: "",
      requires_confirmation: true,
    };
    const complete = {
      kind: "todo_complete" as const,
      title: "买牛奶",
      detail: "",
      done: true,
      requires_confirmation: true,
    };
    const card = {
      kind: "wish_card" as const,
      title: "心意",
      detail: "辛苦了",
      requires_confirmation: true,
    };

    expect(isVisibleDraft(memo, undefined)).toBe(true);
    expect(isVisibleDraft(memo, "couple-space-id")).toBe(true);
    expect(isVisibleDraft(complete, undefined)).toBe(true);
    expect(isVisibleDraft(complete, "couple-space-id")).toBe(true);
    expect(isVisibleDraft(card, undefined)).toBe(false);
    expect(isVisibleDraft(card, "couple-space-id")).toBe(true);
  });

  it("renders memo and todo_complete pending & saved states with exact copy", () => {
    const drafts = parseChatInsight({
      draftActions: [
        {
          kind: "memo",
          title: "今晚和自己约会，喝了一杯热可可",
          detail: "",
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "预约体检",
          detail: "",
          done: true,
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "核对账单",
          detail: "",
          done: false,
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "默认标完成的待办",
          detail: "",
          requires_confirmation: true,
        },
      ],
    })!.draftActions;

    // Companion / solo mode (no relationshipId)
    const pendingSolo = renderWithProviders(
      createElement(AssistantDraftSlips, {
        drafts,
        messageId: "msg-1",
      }),
    );
    expect(pendingSolo).toContain("随记草案");
    expect(pendingSolo).toContain("今晚和自己约会，喝了一杯热可可");
    expect(pendingSolo).toContain("保存随记");
    expect(pendingSolo).toContain("先不保存");

    expect(pendingSolo).toContain("待办状态更新");
    expect(pendingSolo).toContain("预约体检");
    expect(pendingSolo).toContain("确认标为已完成");
    expect(pendingSolo).toContain("核对账单");
    expect(pendingSolo).toContain("确认恢复待办");
    expect(pendingSolo).toContain("默认标完成的待办");
    expect(pendingSolo).toContain("先不改");

    // Couple space mode with saved receipts
    const savedCouple = renderWithProviders(
      createElement(AssistantDraftSlips, {
        drafts,
        relationshipId: "rel-couple-1",
        messageId: "msg-1",
        draftStates: { "0": "saved", "1": "saved", "2": "saved" },
      }),
    );
    expect(savedCouple).toContain("已存入个人随记");
    expect(savedCouple).toContain("已更新待办状态");
    expect(savedCouple).toContain("已完成");
    expect(savedCouple).toContain("已恢复待办");
  });

  it("avoids duplicating title/detail for backend build_memo and build_complete payloads and shows previousDueDate", () => {
    const backendShaped = parseChatInsight({
      draftActions: [
        {
          kind: "memo",
          title: "短随记测试内容",
          detail: "短随记测试内容",
          requires_confirmation: true,
        },
        {
          kind: "memo",
          title: "这是一条较长的随记前段截断…",
          detail: "这是一条较长的随记前段截断后的完整正文内容",
          requires_confirmation: true,
        },
        {
          kind: "todo_complete",
          title: "给绿植浇水",
          detail: "给绿植浇水",
          targetId: "00000000-0000-0000-0000-000000000099",
          done: true,
          previousDueDate: "2026-12-28",
          requires_confirmation: true,
        },
      ],
    })!.draftActions;

    const html = renderWithProviders(
      createElement(AssistantDraftSlips, {
        drafts: backendShaped,
        messageId: "msg-2",
      }),
    );
    expect(html.match(/短随记测试内容/g)).toHaveLength(1);
    expect(html).toContain("这是一条较长的随记前段截断后的完整正文内容");
    expect(html).not.toContain("这是一条较长的随记前段截断…");
    expect(html.match(/给绿植浇水/g)).toHaveLength(1);
    expect(html).toContain("截止 2026-12-28");
    // Internal targetId UUID must never appear in UI output
    expect(html).not.toContain("00000000-0000-0000-0000-000000000099");
  });

  it("calls resolve_agent_draft with memo/todo_complete and invalidates the expected query keys", () => {
    const src = readFileSync(
      "src/features/assistant/chat/insight-panel.tsx",
      "utf8",
    );
    expect(src).toContain('"resolve_agent_draft"');
    expect(src).toContain('action === "memo"');
    expect(src).toContain(
      '["personal-items", "personal-items-days", "life-calendar"]',
    );
    expect(src).toContain('"personal-items-done-count"');
    expect(src).toContain('"due-todos"');
    expect(src).toContain('? "memo"');
    expect(src).toContain('? "todo_complete"');
    expect(src).toContain("sessionGuard(user)");
  });
});

describe("P1-D Feature 2 — Negotiation multi-version proposal comparison view", () => {
  const v1: ProposalSummaryItem = {
    id: "00000000-0000-0000-0000-000000000001",
    version: 1,
    title: "周六上午散步方案",
    description: "周六上午先各自休息，下午去公园走走。",
    rationale_public: "兼顾休息与相处",
    tasks_json: [{ title: "上午各自补觉" }, { title: "下午三点去公园" }],
    status: "invalidated",
  };
  const v2: ProposalSummaryItem = {
    id: "00000000-0000-0000-0000-000000000002",
    version: 2,
    title: "周日午后轻松散步方案",
    description: "改到周日下午，顺路买一杯热饮慢慢聊。",
    rationale_public: "避开周六加班时段",
    tasks_json: [{ title: "周日两点出门" }, { title: "一起买热饮散步" }],
    status: "pending",
  };
  const votes: ProposalVoteItem[] = [
    {
      proposal_id: v1.id,
      user_id: "11111111-1111-1111-1111-111111111111",
      decision: "revise",
    },
  ];

  it("computes accurate status/vote tags without exposing voter identity", () => {
    expect(proposalVersionTag(v1, votes, v2.id)).toBe("已请求调整");
    expect(proposalVersionTag(v2, votes, v2.id)).toBe("当前版本");
    expect(
      proposalVersionTag({ ...v2, status: "agreed" }, votes, v2.id),
    ).toBe("已采纳");
  });

  it("hides comparison when fewer than 2 versions exist and renders full ordered comparison for v2+", () => {
    expect(
      renderToStaticMarkup(
        createElement(ProposalHistoryComparison, {
          proposals: [v1],
          votes,
          currentProposalId: v1.id,
        }),
      ),
    ).toBe("");

    // Pass unsorted input [v2, v1] to verify ascending chronological sorting
    const html = renderToStaticMarkup(
      createElement(ProposalHistoryComparison, {
        proposals: [v2, v1],
        votes,
        currentProposalId: v2.id,
      }),
    );
    expect(html).toContain('class="d1-brief-ref"');
    expect(html).toContain("查看历版共同建议对比（共 2 版）");
    expect(html).toContain("第 1 版");
    expect(html).toContain("第 2 版");
    expect(html.indexOf("第 1 版")).toBeLessThan(html.indexOf("第 2 版"));
    expect(html).toContain("周六上午散步方案");
    expect(html).toContain("周六上午先各自休息，下午去公园走走。");
    expect(html).toContain("下午三点去公园");
    expect(html).toContain("已请求调整");
    expect(html).toContain("周日午后轻松散步方案");
    expect(html).toContain("一起买热饮散步");
    expect(html).toContain("当前版本");
    // Voter user ID must never leak into rendered comparison HTML
    expect(html).not.toContain("11111111-1111-1111-1111-111111111111");

    const agreedHtml = renderToStaticMarkup(
      createElement(ProposalHistoryComparison, {
        proposals: [v1, { ...v2, status: "agreed" }],
        votes,
        currentProposalId: v2.id,
      }),
    );
    expect(agreedHtml).toContain("已采纳");
  });

  it("mounts ProposalHistoryComparison in NegotiationDetail when allProposals.length >= 2", () => {
    const src = readFileSync("src/features/negotiation/pages.tsx", "utf8");
    expect(src).toContain("allProposals.length >= 2");
    expect(src).toContain("<ProposalHistoryComparison");
  });
});

describe("P1-D Feature 3 — Advice card quick navigation & playbook rule removal", () => {
  it("navigates cleanly to /spaces/${relationship_id}/cards with zero pre-filled private text", () => {
    const memoSrc = readFileSync("src/features/memo/page.tsx", "utf8");
    expect(memoSrc).toContain("去空间传达心意");
    expect(memoSrc).toContain("navigate(`/spaces/${item.relationship_id}/cards`)");
    // Ensure no query string or state pre-filling private advice text is attached
    expect(memoSrc).not.toMatch(
      /navigate\(`\/spaces\/\$\{item\.relationship_id\}\/cards\?/,
    );
    expect(memoSrc).not.toMatch(
      /navigate\(`\/spaces\/\$\{item\.relationship_id\}\/cards`,\s*\{/,
    );
  });

  it("calls delete_advice_playbook_rule via ownedRpc with exact parameter names", async () => {
    const spy = vi.spyOn(api, "ownedRpc").mockResolvedValue({
      data: { ok: true },
      error: null,
    } as never);
    try {
      await deleteAdvicePlaybookRule("user-1", "rel-1", "ace_tone_01");
      expect(spy).toHaveBeenCalledWith("user-1", "delete_advice_playbook_rule", {
        p_relationship: "rel-1",
        p_rule_id: "ace_tone_01",
      });
    } finally {
      spy.mockRestore();
    }

    const errSpy = vi.spyOn(api, "ownedRpc").mockResolvedValue({
      data: null,
      error: { message: "FORBIDDEN" },
    } as never);
    try {
      await expect(
        deleteAdvicePlaybookRule("user-1", "rel-1", "ace_tone_01"),
      ).rejects.toThrow("偏好移除失败，请重试。");
    } finally {
      errSpy.mockRestore();
    }
  });

  it("renders a subtle 移除 button on each playbook rule and guards removal with sessionGuard + invalidation", () => {
    const client = new QueryClient();
    // Seed cached playbook data for the null/logged-out default Provider key
    client.setQueryData(
      ["advice-playbook", null, "rel-1"],
      [
        {
          relationshipId: "rel-1",
          rules: [
            {
              id: "ace_tone_1",
              section: "tone",
              content: "建议语气尽量温和，不要说教",
              helpful: 2,
              harmful: 0,
              neutral: 0,
            },
          ],
        },
      ],
    );
    const html = renderWithProviders(
      createElement(AdvicePlaybookSummary, {
        relationshipIds: ["rel-1"],
        spaceName: () => "小屿的空间",
      }),
      client,
    );
    expect(html).toContain("Mango 已记住 1 条相处偏好");
    expect(html).toContain("建议语气尽量温和，不要说教");
    expect(html).toContain("移除");
    expect(html).toContain('aria-label="移除偏好：建议语气尽量温和，不要说教"');

    const feedbackSrc = readFileSync("src/features/insights/feedback.tsx", "utf8");
    expect(feedbackSrc).toContain("deleteAdvicePlaybookRule(user, relationshipId, ruleId)");
    expect(feedbackSrc).toContain("sessionGuard(user)");
    expect(feedbackSrc).toContain('queryKey: ["advice-playbook", user]');
  });
});

describe("P1-D Feature 4 — Standalone Mango 主动关怀 toggle", () => {
  it("parses get_mango_care_setting responses and defaults gracefully to true when absent", () => {
    expect(parseMangoCareEnabled(true)).toBe(true);
    expect(parseMangoCareEnabled(false)).toBe(false);
    expect(parseMangoCareEnabled({ enabled: true })).toBe(true);
    expect(parseMangoCareEnabled({ enabled: false })).toBe(false);
    expect(parseMangoCareEnabled(null)).toBe(true);
    expect(parseMangoCareEnabled(undefined)).toBe(true);
    expect(parseMangoCareEnabled({})).toBe(true);
  });

  it("renders standalone Mango 主动关怀 toggle with accurate description and checked state", () => {
    const defaultClient = new QueryClient();
    const defaultHtml = renderWithProviders(
      createElement(MangoCareSetting),
      defaultClient,
    );
    expect(defaultHtml).toContain("Mango 主动关怀");
    expect(defaultHtml).toContain(
      "在个人陪伴空间，根据近 72 小时情绪与待办节奏，偶尔发出低压力的关心或轻邀请；关闭后不影响个人画像整理。",
    );
    expect(defaultHtml).toContain('role="switch"');
    expect(defaultHtml).toContain('aria-label="Mango 主动关怀"');
    expect(defaultHtml).toContain("checked");

    const disabledClient = new QueryClient();
    disabledClient.setQueryData(["mango-care-setting", null], false);
    const disabledHtml = renderWithProviders(
      createElement(MangoCareSetting),
      disabledClient,
    );
    expect(disabledHtml).toContain('aria-label="Mango 主动关怀"');
    expect(disabledHtml).not.toContain('checked=""');
  });

  it("reads/writes Mango care setting via ownedRpc with sessionGuard and gentle feedback", () => {
    const src = readFileSync("src/features/auth/ai-settings.tsx", "utf8");
    expect(src).toContain('ownedRpc(user, "get_mango_care_setting", {})');
    expect(src).toContain('ownedRpc(user, "set_mango_care_setting", {');
    expect(src).toContain("p_enabled: enabled");
    expect(src).toContain("sessionGuard(user)");
    expect(src).toContain("<MangoCareSetting");
    expect(src).toContain("已开启 Mango 主动关怀");
    expect(src).toContain("已关闭 Mango 主动关怀，个人画像整理不受影响");
  });
});
