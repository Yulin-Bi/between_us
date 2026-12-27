import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";
import {
  currentProposalOf,
  negotiationDetailSchema,
  topicSchema,
} from "../features/negotiation/schema";
import { enqueueAgreementWrite } from "../features/cards/agreement-queue";

const a = crypto.randomUUID(),
  b = crypto.randomUUID();
let db: PGlite;
let space: string;
async function as(user: string) {
  await db.exec(
    `reset role; set role authenticated; select set_config('request.jwt.claim.sub','${user}',false)`,
  );
}
async function one<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ value: T }>("select " + sql + " as value", args))
    .rows[0].value;
}
async function action(user: string, name: string, payload: object) {
  await as(user);
  return one("public.negotiation_action($1,$2::jsonb)", [
    name,
    JSON.stringify(payload),
  ]);
}
async function detail(user: string, id: string) {
  await as(user);
  return negotiationDetailSchema.parse(
    await one("public.get_negotiation_detail($1)", [id]),
  );
}
async function newTopic() {
  const id = crypto.randomUUID();
  await action(a, "start", {
    relationshipId: space,
    topic: "计划",
    requestId: id,
  });
  return id;
}
async function start(user: string, id: string, key: string, version = 1) {
  await db.exec("reset role;set role service_role");
  return one("public.start_negotiation_generation($1,$2,$3,$4)", [
    user,
    id,
    version,
    key,
  ]);
}
async function finish(user: string, id: string, key: string, version = 1) {
  await db.exec("reset role;set role service_role");
  return one<{ proposalId: string }>(
    "public.generation_action('finish',$1,$2,$3,$4,$5::jsonb)",
    [
      user,
      id,
      version,
      key,
      JSON.stringify({
        title: "散步",
        description: "傍晚一起散步",
        rationale_public: "放松",
        tasks: [],
        privacy_risk_flag: false,
      }),
    ],
  );
}
async function alerts() {
  await as(b);
  const cards = await one<Record<string, { alerts: number }>>(
    "public.space_cards(array[$1::uuid])",
    [space],
  );
  return cards[space].alerts;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;create role authenticated;create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}'::jsonb);
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
    insert into auth.users(id) values('${a}'),('${b}');
  `);
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  await as(a);
  space = (
    await one<{ id: string }>(
      `public.relationship_action('create','{"name":"test","type":"friend"}')`,
    )
  ).id;
  const tokenHash = "a".repeat(64);
  await one("public.relationship_action('invite',$1::jsonb)", [
    JSON.stringify({ relationshipId: space, tokenHash }),
  ]);
  await as(b);
  await one("public.relationship_action('accept',$1::jsonb)", [
    JSON.stringify({ tokenHash }),
  ]);
}, 60000);
afterAll(async () => {
  await db?.close();
});

it("parses real detail while recovering an abandoned lease, revising and voting on v2", async () => {
  const id = await newTopic();
  const args = { negotiationId: id, version: 1 };
  expect((await detail(b, id)).c).toBeNull();
  expect(await alerts()).toBe(1);
  await action(b, "join", args);
  await action(a, "approve", { ...args, brief: "A private", consent: true });
  expect((await detail(a, id)).c?.private_draft).toBe("A private");
  expect((await detail(b, id)).peerBrief.brief).toBeNull();
  await action(b, "approve", { ...args, brief: "B private", consent: true });
  expect((await detail(a, id)).n).toMatchObject({
    status: "READY",
    retry_required: false,
  });
  const old = crypto.randomUUID(),
    replacement = crypto.randomUUID();
  const first = await start(a, id, old);
  expect(first).toMatchObject({ topic: "计划" });
  expect(first).not.toHaveProperty("previous_proposal");
  expect(await start(a, id, old)).toEqual({ existing: true });
  await expect(start(b, id, replacement)).rejects.toThrow("CONFLICT");
  await db.exec("reset role");
  await db.query(
    "update public.negotiations set generation_started_at=now()-interval '3 minutes' where id=$1",
    [id],
  );
  expect((await detail(b, id)).n).toMatchObject({
    status: "READY",
    retry_required: true,
  });
  await expect(start(b, id, replacement)).rejects.toThrow("CONFLICT");
  await one("public.start_negotiation_generation($1,$2,1,$3,1)", [
    b,
    id,
    replacement,
  ]);
  await expect(finish(a, id, old)).rejects.toThrow("CONFLICT");
  const p1 = await finish(b, id, replacement);
  expect((await detail(a, id)).proposals[0].id).toBe(p1.proposalId);
  expect(await start(b, id, replacement)).toEqual({ existing: true });
  await db.exec("reset role");
  expect(
    await one(
      "(select sum(calls)::int from private.ai_usage where user_id in ($1,$2))",
      [a, b],
    ),
  ).toBe(1);
  const v1Token = (await detail(a, id)).c!.brief_revision;
  await action(b, "vote", { ...args, ...p1, decision: "accept" });
  await action(a, "vote", { ...args, ...p1, decision: "revise" });
  const collecting = await detail(b, id);
  expect(
    collecting.votes.some((v) => v.user_id === b && v.decision === "accept"),
  ).toBe(true);
  expect(currentProposalOf(collecting)).toBeUndefined();
  const v2 = { ...args, version: 2 };
  await action(a, "approve", {
    ...v2,
    brief: "updated",
    consent: true,
    briefRevision: (await detail(a, id)).c?.brief_revision,
  });
  await expect(
    one("public.set_negotiation_share_brief($1,true,1,$2)", [id, v1Token]),
  ).rejects.toThrow("CONFLICT");
  expect((await detail(b, id)).peerBrief.brief).toBeNull();
  expect((await detail(b, id)).n).toMatchObject({
    status: "READY",
    current_version: 2,
    retry_required: false,
  });
  const second = crypto.randomUUID();
  const revision = await start(b, id, second, 2);
  expect(revision).toMatchObject({
    topic: "计划",
    previous_proposal: { title: "散步", description: "傍晚一起散步" },
  });
  expect(await start(b, id, second, 2)).toEqual({ existing: true });
  const p2 = await finish(b, id, second, 2);
  for (const user of [a, b])
    await action(user, "vote", { ...v2, ...p2, decision: "accept" });
  expect((await detail(a, id)).n.status).toBe("AGREED");
  expect(await alerts()).toBe(0);
});

it("shows an expired invitation consistently before and after detail reconciliation", async () => {
  const id = await newTopic();
  expect(await alerts()).toBe(1);
  await db.exec("reset role");
  await db.query(
    "update public.negotiations set expires_at=now()-interval '1 day' where id=$1",
    [id],
  );
  expect(await alerts()).toBe(0);
  const row = await one(
    "(select to_jsonb(t) from public.negotiation_topics t where id=$1)",
    [id],
  );
  expect(topicSchema.parse(row).status).toBe("EXPIRED");
  expect((await detail(b, id)).n.status).toBe("EXPIRED");
  expect(
    await one("(select status from public.negotiations where id=$1)", [id]),
  ).toBe("EXPIRED");
});

it("binds each invitation adjustment to this round, even with an empty note", async () => {
  const cardId = crypto.randomUUID();
  async function card(user: string, name: string, payload: object) {
    await as(user);
    await one("public.wish_card_action($1,$2::jsonb)", [
      name,
      JSON.stringify(payload),
    ]);
  }
  await card(a, "send", {
    requestId: cardId,
    relationshipId: space,
    content: "散步",
    confirm: true,
  });
  let expectedRevision = 1;
  for (const note of ["周四", "周五", undefined]) {
    await card(b, "reply", {
      cardId,
      expectedRevision: expectedRevision++,
      decision: "revise",
      note,
    });
    await as(a);
    const result = await db.query(
      `select r.content from public.relationship_wish_cards c
       join public.wish_card_replies r on r.card_id=c.id and r.adjustment_round=c.adjustment_round
       where c.id=$1 and r.author_id=c.recipient_id`,
      [cardId],
    );
    expect(result.rows).toEqual(note ? [{ content: note }] : []);
    await card(a, "repropose", {
      cardId,
      expectedRevision: expectedRevision++,
      content: "再约",
    });
    await expect(
      card(b, "reply", { cardId, expectedRevision: 1, decision: "accepted" }),
    ).rejects.toThrow("CONFLICT");
  }
});

it("paginates ongoing, done and archived negotiations separately", async () => {
  await db.exec("reset role");
  await db.query(
    `with rows as (
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
      select gen_random_uuid(),$1,$2,$3,'invite '||n,'accepted','invitation' from generate_series(1,22) n
      returning *
  ) insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done,recipient_done,created_at)
    select id,$1,public_content,public_content<>'invite 1',true,
      case when public_content='invite 1' then now()-interval '1 day' else now() end from rows`,
    [space, a, b],
  );
  await as(a);
  type Page = {
    counts: { ongoing: number; done: number; negotiation: number } | null;
    clock: string | null;
    items: { id: string; origin: string; created_at: string; title: string }[];
  };
  const page = (filter: string, before?: Page["items"][number]) =>
    one<Page>("public.list_relationship_agreements($1,$2,$3,$4,$5,20)", [
      space,
      filter,
      before?.created_at ?? null,
      before?.origin ?? null,
      before?.id ?? null,
    ]);
  const current = await page("ongoing");
  expect(current.counts).toMatchObject({ ongoing: 1, done: 21 });
  expect(current.clock).toBe(await one("public.agenda_clock($1)", [space]));
  expect(current.items).toEqual([
    {
      id: expect.any(String),
      title: "invite 1",
      origin: "card",
      created_at: expect.any(String),
      done: false,
      mine: false,
      peer: true,
      card_id: expect.any(String),
      negotiation_id: null,
    },
  ]);
  const first = await page("done");
  const rest = await page("done", first.items.at(-1));
  expect(first.items).toHaveLength(20);
  expect(rest.items).toHaveLength(1);
  expect(rest.counts).toBeNull();
  expect(rest.clock).toBeNull();
  expect(new Set([...first.items, ...rest.items].map((i) => i.id)).size).toBe(
    21,
  );
  expect((await page("negotiation")).items).toHaveLength(
    current.counts!.negotiation,
  );
  await as(b);
  expect((await page("ongoing")).items).toEqual([
    { ...current.items[0], mine: true, peer: false },
  ]);
});

it("starts writes independently of animation timers and reconciles only the last intent", async () => {
  let release!: () => void;
  const first = new Promise<void>((resolve) => {
    release = resolve;
  });
  const events: string[] = [];
  const settle = async (failed: boolean) => {
    events.push(failed ? "failed" : "ok");
  };
  const a1 = enqueueAgreementWrite(
    "account:agreement",
    async () => {
      events.push("complete");
      await first;
    },
    settle,
  );
  await Promise.resolve();
  expect(events).toEqual(["complete"]);
  const a2 = enqueueAgreementWrite(
    "account:agreement",
    async () => {
      events.push("undo");
      throw Error("offline");
    },
    settle,
  );
  release();
  await Promise.all([a1, a2]);
  expect(events).toEqual(["complete", "undo", "failed"]);
});

it("keeps pending items and the space badge consistent beyond page one", async () => {
  const older = await newTopic();
  for (let i = 0; i < 20; i++)
    await action(b, "start", {
      requestId: crypto.randomUUID(),
      relationshipId: space,
      topic: "newer",
    });
  await as(b);
  const read = (pending: boolean) =>
    one<{
      items: { id: string }[];
      attention: { id: string };
      pendingCount: number;
      clock: string;
    }>("public.list_negotiation_topics($1,$2,null,null,20)", [space, pending]);
  const page = await read(false);
  expect(page.items.some((t) => t.id === older)).toBe(false);
  expect(page.attention.id).toBe(older);
  expect(page.pendingCount).toBe(await alerts());
  expect((await read(true)).items[0].id).toBe(older);
  expect(await one("public.agenda_clock($1)", [space])).toBe(page.clock);
  await action(b, "join", { negotiationId: older, version: 1 });
  expect(await one("public.agenda_clock($1)", [space])).not.toBe(page.clock);
});

it("requires a new manual retry after a failed generation and never double-debits a delayed auto-start", async () => {
  const id = await newTopic();
  const args = { negotiationId: id, version: 1 };
  await action(b, "join", args);
  for (const u of [a, b])
    await action(u, "approve", { ...args, consent: true, brief: "fixture" });
  await db.exec(
    "reset role; update private.ai_usage set last_call=now()-interval '1 minute'",
  );
  const key = crypto.randomUUID();
  await start(a, id, key);
  await one("public.generation_action('fail',$1,$2,1,$3,null)", [a, id, key]);
  expect((await detail(b, id)).n.attempt_count).toBe(1);
  await expect(start(b, id, crypto.randomUUID())).rejects.toThrow("CONFLICT");
  await db.exec("reset role");
  expect(
    await one(
      "(select count(*)::int from private.negotiation_charges where negotiation_id=$1)",
      [id],
    ),
  ).toBe(1);
  await db.exec("set role service_role");
  await one("public.start_negotiation_generation($1,$2,1,$3,1)", [
    b,
    id,
    crypto.randomUUID(),
  ]);
});

it("adds only verified older facts from the claimed space and fences revoked proposals", async () => {
  const rid = crypto.randomUUID(), other = crypto.randomUUID();
  const id = crypto.randomUUID(), req = crypto.randomUUID();
  const params = { negotiationId: id, version: 1 };
  await db.exec("reset role; begin");
  try {
    await db.exec(`
      insert into public.relationships(id,created_by,name,type)
        values('${rid}','${a}','one','friend'),('${other}','${a}','two','friend');
      insert into public.relationship_members(relationship_id,user_id)
        values('${rid}','${a}'),('${rid}','${b}'),('${other}','${a}'),('${other}','${b}');
      insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,kind,created_at)
        select gen_random_uuid(),id,'${a}','${b}','shared source','message',clock_timestamp()
        from public.relationships where id in ('${rid}','${other}');
      create temp table samples as
        select gen_random_uuid() mid,i pos,c.relationship_id rid,r.source_table,r.source_id,r.revision,
          private.memory_source_authorization(r.source_table,r.source_id) aa
        from private.source_revisions r join public.relationship_wish_cards c on c.id=r.source_id
        cross join generate_series(1,10) i
        where r.source_table='relationship_wish_cards' and c.relationship_id in ('${rid}','${other}');
      insert into private.memory_units(id,scope_type,relationship_id,memory_type,content,
        authorization_snapshot,confirmation_state,updated_at,factual_basis)
        select mid,'shared',rid,'shared_fact',case when pos=10 then '陶瓷展提前预约' else '话题-'||pos end,
          aa,'confirmed',now()-pos*interval '1 second',jsonb_build_array(jsonb_build_object('source_id',source_id))
        from samples;
      insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
        select mid,source_table,source_id,revision,aa from samples;
      create table private.openjiuwen_memory_vectors(
        collection_name text, doc_id text, scope_id text, metadata jsonb);
      update private.ai_usage set last_call=now()-interval '1 minute' where user_id='${a}';
    `);
    const [foreign, target, ...more] = await one<{ id: string; version: number; content_sha256: string }[]>(
      `(select jsonb_agg(jsonb_build_object('id',mid,'version',1,
        'content_sha256',encode(sha256(convert_to(private.shared_memory_text(mid),'UTF8')),'hex'))
        order by rid=$1,pos desc) from samples where rid=$1 or pos=10)`, [rid],
    );
    await action(a, "start", { relationshipId: rid, topic: "参观陶瓷展", requestId: id });
    await action(b, "join", params);
    for (const u of [a, b])
      await action(u, "approve", { ...params, brief: "周日下午", consent: true });
    expect(await start(a, id, req)).toMatchObject({
      shared_facts: [1, 2, 3].map((x) => ({ content: "心里话：话题-" + x })),
    });
    const extend = (hints: unknown[] | null, actor = a) => one(
      "public.extend_negotiation_recall($1,$2,1,$3,$4)",
      [actor, id, req, hints === null ? null : JSON.stringify(hints)],
    );
    expect(await extend(null)).toBeNull();
    await db.exec(`reset role;
      insert into private.openjiuwen_memory_vectors
        select 'zhijian_semantic_memories','ledger:'||mid,'shared:'||rid,'{"ledger_version":1}'::jsonb
        from samples;
      set role service_role`);
    expect(await extend(null)).toMatchObject({ relationship_id: rid });
    expect(await extend([foreign, { ...target, version: 2 }, { ...target, content_sha256: "bad" }])).toEqual([]);
    await db.exec("savepoint check_owner");
    await expect(extend([target], b)).rejects.toThrow("STALE_CONTEXT");
    await db.exec("rollback to check_owner; savepoint revoke; reset role");
    await db.query("update private.memory_consents set enabled=false where purpose='space_memory' and relationship_id=$1", [rid]);
    await db.exec("set role service_role");
    await expect(extend([target])).rejects.toThrow("STALE_CONTEXT");
    await db.exec("rollback to revoke");
    expect(await extend([target, target, ...more.slice(0, 3)])).toEqual([
      { content: "心里话：陶瓷展提前预约" },
      { content: "心里话：话题-9" },
      { content: "心里话：话题-8" },
    ]);
    expect(await extend([target])).toEqual([]);
    await db.exec("savepoint change; reset role");
    await db.query("update private.memory_units set version=version+1 where id=$1", [target.id]);
    await expect(finish(a, id, req)).rejects.toThrow("STALE_CONTEXT");
    await db.exec("rollback to change");
    const proposal = await finish(a, id, req);
    await db.exec("reset role");
    expect(await one(`exists(select from private.context_dependencies where artifact_kind='proposal'
      and artifact_id=$1 and dependency_kind='memory' and dependency_id=$2 and dependency_version=1)`,
      [proposal.proposalId, target.id])).toBe(true);
  } finally {
    await db.exec("rollback;reset role");
  }
});

it("closes outstanding invitations when the sender leaves and prevents late acceptance", async () => {
  const invitation = crypto.randomUUID();
  await as(b);
  await one("public.wish_card_action('send',$1)", [
    {
      relationshipId: space,
      requestId: invitation,
      content: "old invitation",
      confirm: true,
    },
  ]);
  await one("public.request_account_deletion()");
  await db.exec("reset role");
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 hour' where user_id=$1",
    [b],
  );
  await db.exec("set role service_role; set request.jwt.claim.sub=''");
  await one("public.execute_account_deletion($1)", [b]);
  await one("public.complete_account_deletion($1)", [b]);
  await as(a);
  await expect(
    one("public.wish_card_action('reply',$1)", [
      { cardId: invitation, decision: "accepted", expectedRevision: 1 },
    ]),
  ).rejects.toThrow("FORBIDDEN");
  expect(
    await one(
      "(select status from public.relationship_wish_cards where id=$1)",
      [invitation],
    ),
  ).toBe("withdrawn");
  expect(
    await one(
      "(select count(*)::int from public.lightweight_agreements where card_id=$1)",
      [invitation],
    ),
  ).toBe(0);
});
