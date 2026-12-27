import { expect, type Page } from "@playwright/test";
import type { SharedMemoryState } from "../../src/features/memory/shared-service";

const owner = "10000000-0000-4000-8000-000000000001";
const peer = "10000000-0000-4000-8000-000000000002";
const space = "20000000-0000-4000-8000-000000000001";
const solo = "20000000-0000-4000-8000-000000000002";
const source = "30000000-0000-4000-8000-000000000001";
const stamp = "2026-10-30T03:00:00Z";
const pattern = {
  id: "40000000-0000-4000-8000-000000000001",
  type: "pattern",
  version: 1,
  content: "你们常把散步当作忙碌后重新靠近彼此的方式。",
  confirmation_state: "candidate",
  confirmed_by_me: false,
  updated_at: stamp,
  factual_basis: [
    { source_id: source, quote: "晚饭后一起去散步，慢慢聊今天的小事。" },
  ],
  source_refs: [{ table: "relationship_wish_cards", id: source, version: 1 }],
};
const fact = {
  ...pattern,
  id: "40000000-0000-4000-8000-000000000002",
  type: "shared_fact",
  content: "不应在共同记忆重复的小邀请",
};
const personal = {
  version: 1,
  onboarding_status: "existing",
  analysis_enabled: true,
  paused: false,
  entries: [
    {
      id: source,
      field: "care",
      value: "先听我说，再给一点建议",
      version: 1,
      suppressed: false,
    },
  ],
  memories: [
    {
      ...pattern,
      source_kind: "inferred",
      lifecycle_state: "active",
      relationship_id: null,
      type: "goal",
      content: "最近想为晚上的自己留出一点安静的时间。",
    },
    {
      ...pattern,
      id: source,
      source_kind: "user_confirmed",
      lifecycle_state: "active",
      relationship_id: null,
      type: "preference",
      content: "不能重复展示的原始偏好",
    },
  ],
};

async function fixture(page: Page, portrait: typeof personal = personal) {
  portrait = structuredClone(portrait);
  const archived: typeof portrait.memories = [];
  const chat = { enabled: portrait.memories.some((m) => "context_tag" in m && m.context_tag === "chat"), version: 0 };
  const state: SharedMemoryState = {
    enabled: true,
    peer_enabled: true,
    member_count: 2,
    items: [structuredClone(pattern), structuredClone(fact)],
  };
  let gate: Promise<void> | null = null;
  let failed = false;
  let notes: object[] = [];
  const calls: string[] = [];
  const adviceItems: {
    id: string;
    relationship_id: string;
    title: string;
    advice: string;
    accepted: boolean;
    is_read: boolean;
    created_at: string;
  }[] = [];
  let feedback: object[] = [];
  let feedbackFailed = false;
  const token = `${Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify({ sub: owner, role: "authenticated", exp: Math.floor(Date.now() / 1000) + 3600 })).toString("base64url")}.fixture`;
  await page.addInitScript(
    ({ token, owner }) => {
      localStorage.setItem(
        "sb-127-auth-token",
        JSON.stringify({
          access_token: token,
          refresh_token: "local-fixture",
          token_type: "bearer",
          expires_at: Math.floor(Date.now() / 1000) + 3600,
          expires_in: 3600,
          user: {
            id: owner,
            aud: "authenticated",
            role: "authenticated",
            app_metadata: {},
            user_metadata: {},
          },
        }),
      );
    },
    { token, owner },
  );
  await page.route("https://agent.fixture.invalid/**", (route) =>
    route.abort(),
  );
  await page.route("http://127.0.0.1:54321/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.split("/").pop()!;
    calls.push(`${req.method()} ${path}`);
    const headers = {
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "*",
      "access-control-allow-methods": "GET,HEAD,POST,PATCH,DELETE,OPTIONS",
      "access-control-expose-headers": "content-range",
      "content-type": "application/json",
    };
    if (req.method() === "OPTIONS")
      return route.fulfill({ status: 204, headers });
    let data: unknown = [];
    if (path === "relationship_advice") data = adviceItems;
    if (path === "advice_feedback") data = feedback;
    if (path === "submit_advice_feedback") {
      if (feedbackFailed)
        return route.fulfill({
          status: 500,
          headers,
          json: { message: "synthetic failed save" },
        });
      const { p_advice, p_feedback, p_reason } = req.postDataJSON();
      feedback = [
        {
          advice_id: p_advice,
          feedback: p_feedback,
          reason: p_reason,
          updated_at: new Date().toISOString(),
        },
      ];
      data = null;
    }
    if (path === "chat_memory_access") data = chat;
    if (path === "set_chat_memory_access") {
      const { p_owner, p_enabled, p_version } = req.postDataJSON();
      expect(p_owner).toBe(owner);
      expect(p_version).toBe(chat.version);
      chat.enabled = p_enabled;
      chat.version++;
      data = chat;
    }
    if (path === "personal_memory_state")
      data = { ...portrait, portrait_count: portrait.memories.length };
    if (path === "personal_portraits") {
      const { p_archived, p_detail } = req.postDataJSON();
      const all = p_archived ? archived : portrait.memories;
      data = { paused: false, memories: all.filter((m) => !p_detail || m.id === p_detail) };
    }
    if (path === "get_memory_sources") {
      const { p_id } = req.postDataJSON();
      const entry = [...portrait.memories, ...archived, ...state.items].find(
        (m) => m.id === p_id,
      );
      data = (entry?.source_refs ?? []).map((s, index) => ({
        table: s.table,
        id: s.id,
        content: s.table === "agent_messages" ? entry?.factual_basis[index]?.quote : `完整来源记录 ${index + 1}：晚饭后一起去散步，慢慢聊今天的小事。回家后，我给自己留了一段安静的时间，读完了喜欢的那本书。`,
        created_at: stamp,
      }));
    }
    if (path === "manage_memory") {
      const { p_id, p_action } = req.postDataJSON();
      const item = portrait.memories.find((m) => m.id === p_id)!;
      if (p_action === "confirm") item.confirmation_state = "confirmed";
      else {
        if (p_action === "archive")
          archived.push({ ...item, lifecycle_state: "archived" });
        portrait.memories = portrait.memories.filter((m) => m.id !== p_id);
      }
      data = null;
    }
    if (path === "correct_memory") {
      const { p_id, p_content } = req.postDataJSON();
      const item = portrait.memories.find((m) => m.id === p_id)!;
      item.content = p_content;
      item.confirmation_state = "confirmed";
      item.version++;
      data = null;
    }
    if (path === "shared_memory_state") {
      if (gate) await gate;
      if (failed)
        return route.fulfill({
          status: 500,
          headers,
          body: JSON.stringify({ message: "fixture error" }),
        });
      data = state;
    }
    if (path === "manage_shared_memory") {
      expect(req.postDataJSON().p_action).toBe("confirm");
      state.items[0].confirmed_by_me = true;
      data = null;
    }
    if (path === "shared_memory_overview")
      data = [
        {
          relationship_id: space,
          enabled: true,
          peer_enabled: true,
          member_count: 2,
          pattern_count: 1,
          pending_count: 1,
          updated_at: stamp,
        },
        {
          relationship_id: solo,
          enabled: true,
          peer_enabled: false,
          member_count: 1,
          pattern_count: 0,
          pending_count: 0,
          updated_at: null,
        },
      ];
    if (path === "space_card_list" || path === "space_directory" || path === "relationships") {
      const cards = {
        [space]: { members: 2, received: 1, open: 1, peerAvatar: 1, alerts: 0 },
        [solo]: { members: 1, received: 0, open: 0, peerAvatar: null, alerts: 0 },
      };
      const spaces = [
        { id: space, name: "一起慢慢走的日子", type: "partner" },
        { id: solo, name: "等你加入的小空间", type: "friend" },
      ];
      data = path === "relationships" ? spaces
        : path === "space_directory" ? { spaces, cards } : cards;
    }
    if (path === "space_home") {
      const id = req.postDataJSON().p_relationship;
      data = [solo, space].includes(id) ? {
        members: id === solo ? 1 : 2,
        received: id === solo ? 0 : 1,
        open: null,
        peerAvatar: id === solo ? null : 1,
        alerts: 0,
        emotionCount: id === solo ? 0 : notes.length,
        items: [],
        clock: "1",
      } : null;
    }
    if (path === "agenda_clock") data = "1";
    if (path === "space_member_profiles")
      data = [
        { user_id: owner, display_name: "测试者", avatar: 0 },
        { user_id: peer, display_name: "同伴", avatar: 1 },
      ];
    if (path === "wish_card_page") data = { items: [], waiting: 0 };
    if (path === "relationship_members")
      data = [{ user_id: owner }, { user_id: peer }];
    if (path === "profiles")
      data = [
        { id: owner, display_name: "测试者", avatar: 0 },
        { id: peer, display_name: "同伴", avatar: 0 },
      ];
    if (path === "create_private_note") {
      const {p_id, p_content, p_mood, p_relationship} = req.postDataJSON();
      const note = {id:p_id, content:p_content, mood:p_mood, relationship_id:p_relationship,
        revision:1, created_at:stamp};
      notes.push(note);
      return route.fulfill({status:200,headers,json:note});
    }
    if (path === "private_notes") {
      if (req.method() === "DELETE") notes = [];
      if (req.method() === "HEAD")
        return route.fulfill({
          status: 200,
          headers: { ...headers, "content-range": `0-0/${notes.length}` },
          body: "",
        });
      data = notes;
    }
    await route.fulfill({
      status: 200,
      headers: { ...headers, "content-range": "*/0" },
      body: JSON.stringify(data),
    });
  });
  return {
    state,
    calls,
    adviceItems,
    failFeedback: (value: boolean) => {
      feedbackFailed = value;
    },
    fail: (value: boolean) => {
      failed = value;
    },
    hold: () => {
      let release!: () => void;
      gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      return release;
    },
  };
}

export {
  fixture,
  owner,
  peer,
  space,
  solo,
  source,
  stamp,
  pattern,
  fact,
  personal,
};
