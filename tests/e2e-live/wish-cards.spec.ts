import { test, expect } from "@playwright/test";
import { createClient } from "@supabase/supabase-js";
import { agentPost } from "./agent-post";

test("真实意愿卡：双方确认、撤回失效、第三人隔离与 Realtime", async () => {
  const url = process.env.VITE_SUPABASE_URL!;
  const key = process.env.VITE_SUPABASE_PUBLISHABLE_KEY!;
  const clients = ["A", "B", "C"].map(() =>
    createClient(url, key, {
      auth: { persistSession: false, autoRefreshToken: false },
    }),
  );
  const users: string[] = [];
  for (const [i, label] of ["A", "B", "C"].entries()) {
    const result = await clients[i].auth.signInWithPassword({
      email: process.env[`E2E_${label}_EMAIL`]!,
      password: process.env[`E2E_${label}_PASSWORD`]!,
    });
    expect(result.error).toBeNull();
    users.push(result.data.user!.id);
  }
  const call = async (i: number, route: "relationships" | "wish-cards", body: object) => {
    const response = await agentPost(clients[i], route, body);
    expect(response.ok, route + " request must succeed").toBe(true);
    return response.json();
  };
  const { id: rid } = await call(0, "relationships", {
    action: "create",
    name: "验收-意愿卡-" + Date.now(),
    type: "friend",
  });
  const invited = await call(0, "relationships", {
    action: "invite",
    relationshipId: rid,
  });
  expect(typeof invited.token).toBe("string");
  await call(1, "relationships", { action: "accept", token: invited.token });
  const cardId = crypto.randomUUID();
  let received = false;
  const channel = clients[1]
    .channel("qa-" + cardId)
    .on(
      "postgres_changes",
      {
        event: "INSERT",
        schema: "public",
        table: "relationship_wish_cards",
        filter: `relationship_id=eq.${rid}`,
      },
      (payload) => {
        if (payload.new.id === cardId) received = true;
      },
    );
  try {
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(
        () => reject(Error("Realtime subscription timeout")),
        15000,
      );
      channel.subscribe((status) => {
        if (status === "SUBSCRIBED") {
          clearTimeout(timer);
          resolve();
        }
      });
    });
    const send = {
      action: "send",
      relationshipId: rid,
      requestId: cardId,
      content: "验收卡片：一起散步",
      confirm: true,
    };
    const unconfirmed = await agentPost(clients[0], "wish-cards", { ...send, confirm: false });
    expect(unconfirmed.status).toBe(422);
    await call(0, "wish-cards", send);
    await expect.poll(() => received, { timeout: 15000 }).toBe(true);
    await call(0, "wish-cards", send);
    const hidden = await clients[2]
      .from("relationship_wish_cards")
      .select("id")
      .eq("id", cardId);
    expect(hidden.error).toBeNull();
    expect(hidden.data).toEqual([]);
    const selfReply = await agentPost(clients[0], "wish-cards", {
      action: "reply", expectedRevision: 1, cardId, decision: "accepted",
    });
    expect([400, 403, 409]).toContain(selfReply.status);
    await call(1, "wish-cards", {
      action: "reply", expectedRevision: 1,
      cardId,
      decision: "accepted",
    });
    await call(1, "wish-cards", {
      action: "reply", expectedRevision: 1,
      cardId,
      decision: "accepted",
    });
    await call(0, "wish-cards", { action: "complete", cardId, done: true });
    let rows = await clients[1]
      .from("lightweight_agreements")
      .select("sender_done,recipient_done")
      .eq("card_id", cardId);
    expect(rows.error).toBeNull();
    expect(rows.data).toEqual([{ sender_done: true, recipient_done: false }]);
    await call(1, "wish-cards", { action: "complete", cardId, done: true });
    rows = await clients[0]
      .from("lightweight_agreements")
      .select("sender_done,recipient_done")
      .eq("card_id", cardId);
    expect(rows.data).toEqual([{ sender_done: true, recipient_done: true }]);
    for (const decision of ["declined", "revise", "withdrawn"]) {
      const id = crypto.randomUUID();
      await call(0, "wish-cards", { ...send, requestId: id });
      if (decision === "withdrawn") {
        await call(0, "wish-cards", { action: "withdraw", expectedRevision: 1, cardId: id });
        const withdrawn = await agentPost(clients[1], "wish-cards", {
          action: "reply", expectedRevision: 1, cardId: id, decision: "accepted",
        });
        expect([400, 403, 409]).toContain(withdrawn.status);
      } else
        await call(1, "wish-cards", { action: "reply", expectedRevision: 1, cardId: id, decision });
      const agreements = await clients[0]
        .from("lightweight_agreements")
        .select("id")
        .eq("card_id", id);
      expect(agreements.error).toBeNull();
      expect(agreements.data).toEqual([]);
    }
    const insert = await clients[0]
      .from("relationship_wish_cards")
      .insert({
        id: crypto.randomUUID(),
        relationship_id: rid,
        sender_id: users[1],
        recipient_id: users[0],
        public_content: "forged",
      });
    expect(insert.error).not.toBeNull();
  } finally {
    await clients[1].removeChannel(channel);
    await Promise.all(clients.map((client) => client.auth.signOut()));
  }
});
