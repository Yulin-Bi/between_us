import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { parseChatInsight, type ChatInsight } from "../../../lib/agent-client";
import { AssistantThoughtBlock, hasVisibleThought } from "./insight-panel";
import { executeChatRequest } from "./request-protocol";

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
  expect(single({ tool: "draft_action_suggestion", kind: "todo" })).toBe("");
  expect(
    single({
      tool: "recall_my_memories",
      count: 1,
      sharedCount: 2,
      personalCount: 1,
    }),
  ).not.toContain("共同 2 条");
});
