import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { parseChatInsight, type ChatInsight } from "../../../lib/agent-client";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AssistantDraftSlips, AssistantThoughtBlock, hasVisibleThought } from "./insight-panel";
import { executeChatRequest } from "./request-protocol";
import { Provider } from "../../../app/provider";
import { setSessionOwner } from "../../../lib/session-boundary";
import { prepareCardDraft, readCardDraft } from "../../cards/chat-draft";

function render(insight?: ChatInsight) {
  if (!insight) return "";
  return renderToStaticMarkup(
    createElement(AssistantThoughtBlock, { insight }),
  );
}

const tools = [
  {
    tool: "read_my_memos",
    count: 0,
    mode: "count",
    total: 18,
    kind: "todo",
    status: "overdue",
  },
  {
    tool: "read_my_memos",
    count: 2,
    kind: "memo",
    mode: "list",
    page: 1,
    hasMore: true,
    keyword: true,
  },
  {
    tool: "read_my_memos",
    count: 1,
    kind: "memo",
    mode: "list",
    page: 2,
    truncated: true,
  },
];
const saved = {
  threadId: "thread",
  assistantMessageId: "answer-id",
  message: "question",
  answer: "answer",
};
const request = {
  requestId: "request",
  relationshipId: "space",
  message: "question",
};

it("distinguishes the lookup before a todo update draft from ordinary reads", () => {
  const toolCalls = [tools[0], { tool: "draft_update_todo", kind: "todo_update" }];
  expect(render(parseChatInsight({ toolCalls }))).toMatch(/待办修改前.*共 18 条/);
});

it("renders ordered pages, totals and truncation consistently after streaming, restore and history refresh", async () => {
  const data = { toolCalls: tools, recalledMemories: [], draftActions: [] };
  const frames = [
    { type: "insight", ...data },
    { type: "done", ...saved },
  ]
    .map((e) => "data: " + JSON.stringify(e) + "\n\n")
    .join("");
  const history = parseChatInsight(data);
  const live = await executeChatRequest(
    request,
    {
      status: async () => ({ status: "missing" }),
      send: async () => new Response(frames),
    },
    new AbortController().signal,
    () => {},
    () => {},
  );
  const restored = await executeChatRequest(
    request,
    {
      status: async () => ({
        ...saved,
        status: "completed",
        insight: data as ChatInsight,
      }),
      send: async () => {
        throw Error("unexpected resend");
      },
    },
    new AbortController().signal,
    () => {},
    () => {},
  );
  expect(live.insight).toEqual(history);
  expect(restored.insight).toEqual(history);
  const html = render(history);
  expect(html.match(/class="chat-source-entry"/g)).toHaveLength(3);
  expect(html).toMatch(
    /待办.*共 18 条.*已逾期且未完成.*已按关键词筛选.*第 1 页.*还有下一页.*第 2 页.*内容有节选/,
  );
});

it("shows the correct date field, day counting basis and current agreement status", () => {
  const html = render(
    parseChatInsight({
      toolCalls: [
        {
          tool: "read_my_emotions",
          count: 0,
          mode: "days",
          total: 2,
          mood: "distress",
          startDate: "2026-01-01",
          endDate: "2026-01-31",
        },
        {
          tool: "read_shared_agreements",
          count: 0,
          mode: "count",
          total: 1,
          status: "done",
          startDate: "2026-02-01",
        },
        {
          tool: "read_my_memos",
          kind: "todo",
          dateField: "due",
          startDate: "2026-03-01",
          count: 1,
        },
        {
          tool: "read_my_memos",
          kind: "todo",
          dateField: "completed",
          startDate: "2026-04-01",
          count: 1,
        },
        {
          tool: "read_my_memos",
          kind: "todo",
          dateField: "completed",
          mode: "days",
          total: 4,
          count: 0,
        },
      ],
    }),
  );
  expect(html).toMatch(
    /共 2 天.*2026-01-01 至 2026-01-31.*疲倦.*做错事.*按北京时间去重/,
  );
  expect(html).toMatch(/共 1 条.*创建日 2026-02-01 起.*双方均已完成/);
  expect(html).toMatch(/截止日 2026-03-01.*完成日 2026-04-01/);
  expect(html).toContain("按完成日统计");
  expect(html).not.toContain("未找到");
});

it("shows recall only from executed tools and withholds all raw record content", () => {
  const legacy = {
    recalledMemories: [
      { id: "HIDDEN", content: "HIDDEN", domain: "personal_ltm" },
    ],
  };
  expect(hasVisibleThought(parseChatInsight(legacy))).toBe(false);
  const parsed = parseChatInsight({
    ...legacy,
    toolCalls: [
      null,
      { tool: "HIDDEN", count: 123 },
      {
        tool: "recall_my_memories",
        count: 3,
        personalCount: 1,
        sharedCount: 2,
        q: "HIDDEN",
      },
      {
        tool: "read_my_emotions",
        mood: "HIDDEN",
        startDate: "2026-02-30",
        endDate: "HIDDEN",
        id: "HIDDEN",
        status: "HIDDEN",
        total: -1,
        keyword: "HIDDEN",
      },
    ],
  });
  expect(JSON.stringify(parsed)).not.toMatch(/HIDDEN|2026-02-30/);
  const html = render(parsed);
  expect(html).toMatch(/个人 1 条.*共同 2 条/);
  expect(html).not.toMatch(/已参考|HIDDEN/);
  expect(html).toContain("未必全部采用");
});

it("distinguishes zero results from a budget stop and leaves legacy zero-count lookups ambiguous", () => {
  const single = (call: object) =>
    render(parseChatInsight({ toolCalls: [call] }));
  expect(single({ tool: "recall_my_memories", count: 0 })).toContain(
    "未找到匹配记录",
  );
  expect(
    single({
      tool: "read_my_memos",
      count: 0,
      mode: "count",
      total: 0,
      outcome: "empty",
    }),
  ).toContain("共 0 条");
  const budget = single({
    tool: "read_my_memos",
    count: 0,
    mode: "list",
    outcome: "budget",
  });
  expect(budget).toContain("达到本轮资料上限");
  expect(budget).not.toContain("未找到");
  expect(single({ tool: "read_my_memos", count: 0 })).not.toContain("未找到");
  expect(single({ tool: "draft_action_suggestion", kind: "invitation" })).toBe("");
  expect(single({ tool: "draft_new_todo", kind: "todo" })).toBe("");
  expect(single({ tool: "draft_update_todo", kind: "todo_update" })).toBe("");
  expect(single({ tool: "draft_new_memo", kind: "memo" })).toBe("");
  expect(single({ tool: "draft_complete_todo", kind: "todo_complete" })).toBe("");
  expect(
    single({
      tool: "recall_my_memories",
      count: 1,
      sharedCount: 2,
      personalCount: 1,
    }),
  ).not.toContain("共同 2 条");
});

it("presents an invitation for editing in its space and shows a receipt only after confirmation", () => {
  const client = new QueryClient();
  const invitation = { kind: "invitation" as const, title: "下午茶", detail: "一起喝茶吗？", requires_confirmation: true };
  const slips = (relationshipId?: string, saved = false) => renderToStaticMarkup(
    createElement(QueryClientProvider, { client }, createElement(MemoryRouter, {},
      createElement(Provider, { children: createElement(AssistantDraftSlips, {
        drafts: [invitation], relationshipId, messageId: "saved-message",
        draftStates: saved ? { "0": "saved" } : undefined,
      }) }),
    )),
  );
  expect(slips()).toBe("");
  const pending = slips("space");
  expect(pending).toContain("编辑小邀请");
  expect(pending).not.toMatch(/已发送|加入待办/);
  expect(slips("space", true)).toContain("已发送小邀请");
});

it("renders create and update todo confirmation cards with due dates in solo and space modes and sanitizes invalid drafts", () => {
  const client = new QueryClient();
  const parsed = parseChatInsight({
    draftActions: [
      { kind: "todo", title: "下午去洗牙", detail: "", dueDate: "2026-12-29", requires_confirmation: true },
      {
        kind: "todo_update",
        title: "去口腔医院洗牙",
        detail: "",
        dueDate: "2026-12-31",
        previousTitle: "下午去洗牙",
        previousDueDate: "2026-12-29",
        previousCreatedAt: "2026-12-20T17:00:00+08:00",
        requires_confirmation: true,
      },
      {
        kind: "todo_update",
        title: "取消截止日测试",
        detail: "",
        dueDate: null,
        previousTitle: "取消截止日测试",
        previousDueDate: "2026-12-29",
        requires_confirmation: true,
      },
      { kind: "todo", title: "缺少确认标记", detail: "", requires_confirmation: false },
      { kind: "todo_update", title: "缺少原待办", detail: "", requires_confirmation: true },
    ],
  });
  expect(parsed?.draftActions).toHaveLength(3);
  const renderSlips = (relationshipId?: string, draftStates?: Record<string, "saved" | "dismissed">) =>
    renderToStaticMarkup(
      createElement(QueryClientProvider, { client }, createElement(MemoryRouter, {},
        createElement(Provider, { children: createElement(AssistantDraftSlips, {
          drafts: parsed!.draftActions, relationshipId, messageId: "saved-message", draftStates,
        }) }),
      )),
    );
  const soloHtml = renderSlips(undefined);
  expect(soloHtml).toContain("待办草案");
  expect(soloHtml).toContain("截止 2026-12-29");
  expect(soloHtml).toContain("+ 加入待办");
  expect(soloHtml).toContain("修改待办草案");
  expect(soloHtml).toContain("原待办");
  expect(soloHtml).toContain("修改为");
  expect(soloHtml).toContain("截止 2026-12-31");
  expect(soloHtml).toContain("确认修改");
  expect(soloHtml).toContain("取消截止日");
  const savedHtml = renderSlips("space", { "0": "saved", "1": "saved" });
  expect(savedHtml).toContain("已加入待办");
  expect(savedHtml).toContain("已更新待办");
});

it("renders memo and todo_complete confirmation cards in solo and space modes", () => {
  const client = new QueryClient();
  const parsed = parseChatInsight({
    draftActions: [
      { kind: "memo", title: "今天散步吹到晚风很舒服", detail: "", requires_confirmation: true },
      { kind: "todo_complete", title: "去拿快递", detail: "", done: true, requires_confirmation: true },
      { kind: "todo_complete", title: "回访牙医", detail: "", done: false, requires_confirmation: true },
      { kind: "todo_complete", title: "非法完成标记", detail: "", done: "yes", requires_confirmation: true },
      { kind: "memo", title: "缺少确认标记", detail: "", requires_confirmation: false },
    ],
  });
  expect(parsed?.draftActions).toHaveLength(3);
  const renderSlips = (relationshipId?: string, draftStates?: Record<string, "saved" | "dismissed">) =>
    renderToStaticMarkup(
      createElement(QueryClientProvider, { client }, createElement(MemoryRouter, {},
        createElement(Provider, { children: createElement(AssistantDraftSlips, {
          drafts: parsed!.draftActions, relationshipId, messageId: "saved-message", draftStates,
        }) }),
      )),
    );
  const soloHtml = renderSlips(undefined);
  expect(soloHtml).toContain("随记草案");
  expect(soloHtml).toContain("今天散步吹到晚风很舒服");
  expect(soloHtml).toContain("保存随记");
  expect(soloHtml).toContain("先不保存");
  expect(soloHtml).toContain("待办状态更新");
  expect(soloHtml).toContain("去拿快递");
  expect(soloHtml).toContain("确认标为已完成");
  expect(soloHtml).toContain("回访牙医");
  expect(soloHtml).toContain("确认恢复待办");
  expect(soloHtml).toContain("先不改");

  const spaceSavedHtml = renderSlips("space", { "0": "saved", "1": "saved", "2": "saved" });
  expect(spaceSavedHtml).toContain("已存入个人随记");
  expect(spaceSavedHtml).toContain("已更新待办状态");
});

it("keeps card content out of history and expires the reference across sessions", () => {
  const client = new QueryClient();
  const draft = { sourceMessageId: "m1", draftIndex: 0, content: "一起去划船吗？" };
  setSessionOwner("a");
  try {
    const state = prepareCardDraft(client, "a", "space", "invitation", draft);
    expect(state).toEqual({ draftRef: expect.any(String) });
    const read = () => readCardDraft(client, "space", "invitation", state);
    expect(read()).toMatchObject(draft);
    expect(readCardDraft(client, "elsewhere", "invitation", state)).toBeUndefined();
    expect(readCardDraft(client, "space", "message", state)).toBeUndefined();
    setSessionOwner("b");
    expect(read()).toBeUndefined();
    setSessionOwner("a");
    expect(read()).toBeUndefined();
  } finally {
    client.clear();
    setSessionOwner(null);
  }
});
