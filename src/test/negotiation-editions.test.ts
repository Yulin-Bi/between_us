import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const a = crypto.randomUUID(),
  b = crypto.randomUUID(),
  outsider = crypto.randomUUID();
let db: PGlite;
let space: string;
let legacy: string;
const raw = "原稿标记，我怕计划又临时变了。";
const confirmed = "确认稿标记，有变化请早点告诉我。";

async function as(id: string) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id]);
}

async function one<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>("select " + sql + " as v", args)).rows[0].v;
}

async function action(user: string, name: string, payload: object) {
  await as(user);
  return one("public.negotiation_action($1,$2::jsonb)", [
    name,
    JSON.stringify(payload),
  ]);
}

async function topic() {
  const id = crypto.randomUUID();
  await action(a, "start", {
    requestId: id,
    relationshipId: space,
    topic: "晚饭时间",
  });
  await action(b, "join", { negotiationId: id, version: 1 });
  return id;
}

async function detail(user: string, id: string) {
  await as(user);
  return one<{
    c: {
      brief_revision: string;
      private_draft: string;
      share_original: boolean;
      share_with_peer: boolean;
    } | null;
    peerBrief: { brief: string | null; shared: boolean };
    contributionVersions: {
      version: number;
      brief: string;
      original_brief: string | null;
    }[];
  }>("public.get_negotiation_detail($1)", [id]);
}

async function revision(id: string, user: string = a) {
  return (await detail(user, id)).c!.brief_revision;
}

async function share(
  id: string,
  kind: string,
  token: string,
  version = 1,
  user: string = a,
) {
  await as(user);
  return one("public.set_negotiation_share_version($1,$2,$3,$4)", [
    id,
    kind,
    version,
    token,
  ]);
}

async function seenByPeer(id: string, text: string | null) {
  const { peerBrief } = await detail(b, id);
  expect(peerBrief.brief).toBe(text);
  expect(peerBrief.shared).toBe(text !== null);
  expect(await one("public.get_peer_shared_brief($1)", [id])).toEqual(
    peerBrief,
  );
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
    insert into auth.users(id) values('${a}'),('${b}'),('${outsider}');
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file === "202612210167_negotiation_editions.sql") {
      await as(a);
      space = (
        await one<{ id: string }>(
          `public.relationship_action('create','{"name":"合成空间","type":"couple"}')`,
        )
      ).id;
      const tokenHash = "d".repeat(64);
      await one("public.relationship_action('invite',$1::jsonb)", [
        JSON.stringify({ relationshipId: space, tokenHash }),
      ]);
      await as(b);
      await one("public.relationship_action('accept',$1::jsonb)", [
        JSON.stringify({ tokenHash }),
      ]);
      legacy = await topic();
      await action(a, "approve", {
        negotiationId: legacy,
        version: 1,
        consent: true,
        brief: confirmed,
        shareWithPeer: true,
      });
      await db.exec("reset role;reset request.jwt.claim.sub");
    }
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 60000);
afterAll(async () => {
  await db?.close();
});

it("preserves pre-upgrade submissions without guessing an original", async () => {
  const own = await detail(a, legacy);
  expect(own.contributionVersions).toMatchObject([
    { version: 1, brief: confirmed, original_brief: null },
  ]);
  expect(own.c).toMatchObject({ share_with_peer: true, share_original: false });
  await expect(
    share(legacy, "original", own.c!.brief_revision),
  ).rejects.toThrow("CONFLICT");
  await seenByPeer(legacy, confirmed);
});

it("exposes one chosen edition only, with a revision check on new and legacy toggles", async () => {
  const id = await topic();
  await action(a, "approve", {
    negotiationId: id,
    version: 1,
    consent: true,
    brief: confirmed,
    originalBrief: raw,
    shareOriginal: true,
  });
  const owner = await detail(a, id);
  expect(owner.contributionVersions).toMatchObject([
    { version: 1, brief: confirmed, original_brief: raw },
  ]);
  expect(owner.c).toMatchObject({
    private_draft: confirmed,
    share_with_peer: false,
    share_original: false,
  });
  await seenByPeer(id, null);
  const token = owner.c!.brief_revision;
  await expect(share(id, "original", token, 1, b)).rejects.toThrow("CONFLICT");
  await expect(share(id, "original", token, 1, outsider)).rejects.toThrow(
    "FORBIDDEN",
  );
  await expect(share(id, "any", token)).rejects.toThrow("CONFLICT");
  await share(id, "confirmed", token);
  await seenByPeer(id, confirmed);
  expect(JSON.stringify(await detail(b, id))).not.toContain(raw);
  await expect(share(id, "original", token)).rejects.toThrow("CONFLICT");
  await share(id, "original", await revision(id));
  await seenByPeer(id, raw);
  expect(JSON.stringify(await detail(b, id))).not.toContain(confirmed);
  expect((await detail(b, id)).contributionVersions).toEqual([]);
  expect(
    (
      await db.query(
        "select * from public.contribution_versions where negotiation_id=$1",
        [id],
      )
    ).rows,
  ).toHaveLength(0);
  expect(
    (
      await db.query(
        "select * from public.negotiation_contributions where negotiation_id=$1",
        [id],
      )
    ).rows,
  ).toHaveLength(0);
  const legacyToggle = async (value: boolean) =>
    one("public.set_negotiation_share_brief($1,$2,1,$3)", [
      id,
      value,
      await revision(id),
    ]);
  await legacyToggle(false);
  await seenByPeer(id, null);
  await legacyToggle(true);
  await seenByPeer(id, confirmed);
  await share(id, "original", await revision(id));
  await legacyToggle(true);
  await seenByPeer(id, confirmed);
  await share(id, "private", await revision(id));
  await seenByPeer(id, null);
  await expect(detail(outsider, id)).rejects.toThrow("FORBIDDEN");
  await db.exec("reset role");
  expect(
    await one(`has_function_privilege('anon','public.set_negotiation_share_version(uuid,text,int,uuid)','execute')
    or has_function_privilege('service_role','public.set_negotiation_share_version(uuid,text,int,uuid)','execute')`),
  ).toBe(false);
  expect(
    await one(`exists(select from pg_publication_tables where pubname='supabase_realtime' and schemaname='public'
    and tablename in ('contribution_versions','negotiation_contributions'))`),
  ).toBe(false);
});

it("does not retain an original across a same-round replacement, draft, expiry or stale tab", async () => {
  const id = await topic();
  const args = {
    negotiationId: id,
    version: 1,
    brief: confirmed,
    consent: true,
  };
  for (const originalBrief of [true, 123, "", "  ", "x".repeat(2001)]) {
    await expect(
      action(a, "approve", { ...args, originalBrief }),
    ).rejects.toThrow("INVALID_INPUT");
  }
  await expect(
    action(a, "approve", { ...args, shareOriginal: true, shareWithPeer: true }),
  ).rejects.toThrow("INVALID_INPUT");
  await expect(
    action(a, "approve", {
      ...args,
      originalBrief: raw,
      shareOriginal: "true",
      shareWithPeer: true,
    }),
  ).rejects.toThrow("INVALID_INPUT");
  await action(a, "approve", {
    ...args,
    originalBrief: raw,
    shareWithPeer: true,
    shareOriginal: true,
  });
  await seenByPeer(id, raw);
  const stale = await revision(id);
  await action(a, "approve", {
    ...args,
    briefRevision: stale,
    originalBrief: "新原稿",
  });
  await seenByPeer(id, null);
  await expect(
    action(a, "approve", {
      ...args,
      briefRevision: stale,
      shareWithPeer: true,
    }),
  ).rejects.toThrow("CONFLICT");
  await expect(share(id, "original", stale)).rejects.toThrow("CONFLICT");
  await share(id, "original", await revision(id));
  await seenByPeer(id, "新原稿");
  await action(a, "draft", {
    ...args,
    briefRevision: await revision(id),
    brief: "仅本人草稿",
  });
  await seenByPeer(id, null);
  expect((await detail(a, id)).contributionVersions).toMatchObject([
    { brief: "仅本人草稿", original_brief: null },
  ]);
  await expect(share(id, "confirmed", await revision(id))).rejects.toThrow(
    "CONFLICT",
  );
  await action(a, "approve", {
    ...args,
    briefRevision: await revision(id),
    shareWithPeer: true,
  });
  await seenByPeer(id, confirmed);
  await expect(share(id, "original", await revision(id))).rejects.toThrow(
    "CONFLICT",
  );
  await action(a, "approve", {
    ...args,
    originalBrief: raw,
    briefRevision: await revision(id),
    shareWithPeer: true,
    shareOriginal: true,
  });
  const latest = await revision(id);
  await db.exec("reset role");
  await db.query(
    "update public.negotiations set expires_at=clock_timestamp() where id=$1",
    [id],
  );
  await expect(share(id, "original", latest)).rejects.toThrow("CONFLICT");
  await seenByPeer(id, null);
  expect((await detail(a, id)).c).toMatchObject({
    share_original: false,
    share_with_peer: false,
  });
});

it("keeps legacy approvals confirmed-only, carries both editions for the retained member and resets sharing on revise", async () => {
  const id = await topic();
  const args = { negotiationId: id, version: 1 };
  const submit = {
    ...args,
    consent: true,
    shareWithPeer: true,
    shareOriginal: true,
  };
  await action(a, "approve", {
    ...submit,
    brief: confirmed,
    originalBrief: raw,
  });
  await action(b, "approve", {
    ...submit,
    brief: "七点前确认",
    originalBrief: "对方的私有原稿",
  });
  const old = await revision(id);
  await db.exec("reset role;set role service_role");
  const key = crypto.randomUUID();
  const claim = await one<{ briefs: { approved_brief: string }[] }>(
    "public.start_negotiation_generation($1,$2,1,$3)",
    [a, id, key],
  );
  expect(claim.briefs.map((x) => x.approved_brief).sort()).toEqual(
    [confirmed, "七点前确认"].sort(),
  );
  expect(JSON.stringify(claim)).not.toContain(raw);
  expect(JSON.stringify(claim)).not.toContain("对方的私有原稿");
  await share(id, "confirmed", old);
  await share(id, "original", await revision(id));
  const beforeRevise = await revision(id);
  await db.exec("reset role;set role service_role");
  const proposal = await one<{ proposalId: string }>(
    "public.generation_action('finish',$1,$2,1,$3,$4::jsonb)",
    [
      a,
      id,
      key,
      JSON.stringify({
        title: "晚饭",
        description: "早点安排",
        rationale_public: "兼顾心愿",
        tasks: [],
        privacy_risk_flag: false,
      }),
    ],
  );
  await action(a, "vote", { ...args, ...proposal, decision: "accept" });
  await action(b, "vote", { ...args, ...proposal, decision: "revise" });
  await seenByPeer(id, null);
  expect((await detail(a, id)).peerBrief.brief).toBeNull();
  const retained = await detail(a, id);
  expect(retained.c).toMatchObject({
    share_original: false,
    share_with_peer: false,
    private_draft: confirmed,
  });
  expect(retained.contributionVersions).toMatchObject(
    [1, 2].map((version) => ({
      version,
      brief: confirmed,
      original_brief: raw,
    })),
  );
  await expect(share(id, "original", beforeRevise, 2)).rejects.toThrow(
    "CONFLICT",
  );
  await share(id, "original", await revision(id), 2);
  await seenByPeer(id, raw);
  const editor = await detail(b, id);
  expect(editor.c!.private_draft).toBe("七点前确认");
  expect(editor.contributionVersions).toHaveLength(1);
  await action(b, "approve", {
    ...submit,
    version: 2,
    brief: "六点前确认",
    originalBrief: "修订私稿",
    briefRevision: editor.c!.brief_revision,
    shareOriginal: false,
  });
  expect((await detail(a, id)).peerBrief.brief).toBe("六点前确认");
  expect((await detail(b, id)).contributionVersions).toMatchObject([
    { version: 1, brief: "七点前确认", original_brief: "对方的私有原稿" },
    { version: 2, brief: "六点前确认", original_brief: "修订私稿" },
  ]);
  await action(a, "revoke", { negotiationId: id, version: 2 });
  await seenByPeer(id, null);
  expect((await detail(a, id)).peerBrief.brief).toBeNull();
});

it.each(["submission", "feedback"])("closes optional context on opt-out via %s",async(via)=>{
  const id = await topic();
  const args = {negotiationId:id,version:1,consent:true,brief:confirmed,referenceOriginal:true};
  await action(a,"approve",{...args,originalBrief:raw,referenceContext:via !== "submission"});
  await action(b,"approve",{...args,originalBrief:"想早点见面"});
  await seenByPeer(id,null);
  await db.exec("reset role;update private.ai_usage set last_call=now()-interval '1 minute';set role service_role");
  const claim=await one<{briefs:{reference_context:boolean;communication_signals?:string[]}[];shared_facts:unknown[]}>(
    via === "feedback" ? "public.start_negotiation_generation($1,$2,1,$3,0,false)" :
    "public.start_negotiation_generation($1,$2,1,$3)",[b,id,crypto.randomUUID()]);
  expect(claim.briefs).toHaveLength(2);
  expect(claim.briefs.every(x=>x.reference_context===false && !x.communication_signals)).toBe(true);
  expect(claim.shared_facts).toEqual([]);
  expect(claim).not.toHaveProperty("previous_proposal");
  await db.exec("reset role;update private.ai_usage set last_call=now()-interval '1 minute'");
});

it("uses each consenting owner's matching original only inside the active claim", async () => {
  const id = await topic();
  const args = {
    negotiationId: id,
    version: 1,
    consent: true,
    brief: confirmed,
    shareWithPeer: false,
    referenceOriginal: true,
  };
  const other = "我周五要复诊，这件事请保密。";
  await action(a, "approve", { ...args, originalBrief: raw });
  await action(b, "approve", { ...args, originalBrief: other });
  await seenByPeer(id, null);
  expect(JSON.stringify(await detail(a, id))).not.toContain(other);
  expect(JSON.stringify(await detail(b, id))).not.toContain(raw);
  const key = crypto.randomUUID();
  const start = "public.start_negotiation_generation($1,$2,1,$3)";
  await expect(one(start, [a, id, key])).rejects.toThrow();
  await db.exec("reset role;set role service_role");
  const claim = await one<{
    briefs: { approved_brief: string; original_brief: string }[];
  }>(start, [b, id, key]);
  expect(claim.briefs.map((p) => p.original_brief)).toEqual(
    [a, b].sort().map((u) => (u === a ? raw : other)),
  );
  expect(claim.briefs.map((p) => p.approved_brief)).toEqual([
    confirmed,
    confirmed,
  ]);
  expect(await one(start, [b, id, key])).toEqual({ existing: true });
  await db.exec("reset role");
  const refs = await one<string>(
    "(select briefs::text from private.negotiation_memory_snapshots where request_id=$1)",
    [key],
  );
  expect(refs).toContain("original_hash");
  expect(refs).not.toContain(raw);
  expect(refs).not.toContain(other);
  const finish = "public.generation_action('finish',$1,$2,1,$3,$4::jsonb)";
  const result = JSON.stringify({
    title: "晚饭",
    description: "早点安排",
    rationale_public: "兼顾心愿",
    tasks: [],
    privacy_risk_flag: false,
  });
  await db.query(
    "update public.contribution_versions set original_brief='更正后的原稿' where negotiation_id=$1 and user_id=$2",
    [id, a],
  );
  await db.exec("set role service_role");
  await expect(one(finish, [b, id, key, result])).rejects.toThrow(
    "STALE_CONTEXT",
  );
  await db.exec("reset role");
  await db.query(
    "update public.contribution_versions set original_brief=$3 where negotiation_id=$1 and user_id=$2",
    [id, a, raw],
  );
  await db.exec("set role service_role");
  const proposal = await one<{ proposalId: string }>(finish, [
    b,
    id,
    key,
    result,
  ]);
  await seenByPeer(id, null);
  expect(JSON.stringify(await detail(a, id))).not.toContain(other);
  await action(a, "vote", {
    negotiationId: id,
    version: 1,
    ...proposal,
    decision: "accept",
  });
  await action(b, "vote", {
    negotiationId: id,
    version: 1,
    ...proposal,
    decision: "revise",
  });
  await action(b, "approve", {
    ...args,
    version: 2,
    originalBrief: "本轮替换",
    briefRevision: await revision(id, b),
  });
  await db.exec(
    "reset role;update private.ai_usage set last_call=now()-interval '1 minute';set role service_role",
  );
  const second = await one<{ briefs: { original_brief: string }[] }>(
    "public.start_negotiation_generation($1,$2,2,$3)",
    [a, id, crypto.randomUUID()],
  );
  expect(second.briefs.map((p) => p.original_brief).sort()).toEqual(
    [raw, "本轮替换"].sort(),
  );
  expect(JSON.stringify(second)).not.toContain(other);
});

it("passes peer share visibility into generation claim and blocks finish if original sharing is revoked mid-flight", async () => {
  const id = await topic();
  await action(a, "approve", {
    negotiationId: id,
    version: 1,
    consent: true,
    brief: confirmed,
    originalBrief: raw,
    shareWithPeer: true,
    shareOriginal: true,
    referenceOriginal: true,
  });
  await action(b, "approve", {
    negotiationId: id,
    version: 1,
    consent: true,
    brief: confirmed,
    shareWithPeer: false,
  });
  const key = crypto.randomUUID();
  await db.exec("reset role;update private.ai_usage set last_call=now()-interval '1 minute';set role service_role");
  const claim = await one<{
    briefs: { approved_brief: string; original_brief?: string; share_with_peer?: boolean; share_original?: boolean }[];
  }>("public.start_negotiation_generation($1,$2,1,$3)", [a, id, key]);
  const shared = claim.briefs.find((p) => p.original_brief === raw);
  const keptPrivate = claim.briefs.find((p) => !p.original_brief);
  expect(shared?.share_with_peer).toBe(true);
  expect(shared?.share_original).toBe(true);
  expect(keptPrivate?.share_with_peer).toBeUndefined();

  // Revoking original sharing mid-generation must fail finish with STALE_CONTEXT.
  await db.exec("reset role");
  await db.query(
    "update public.negotiation_contributions set share_original = false where negotiation_id = $1 and user_id = $2",
    [id, a],
  );
  const result = JSON.stringify({
    title: "周末沟通",
    description: "按双方约定的节奏来。",
    rationale_public: "尊重各自边界。",
    tasks: [],
    privacy_risk_flag: false,
  });
  await db.exec("set role service_role");
  await expect(
    one("public.generation_action('finish',$1,$2,1,$3,$4::jsonb)", [a, id, key, result]),
  ).rejects.toThrow("STALE_CONTEXT");

  // Restoring original sharing lets finish commit cleanly.
  await db.exec("reset role");
  await db.query(
    "update public.negotiation_contributions set share_original = true where negotiation_id = $1 and user_id = $2",
    [id, a],
  );
  await db.exec("set role service_role");
  const committed = await one<{ proposalId: string }>(
    "public.generation_action('finish',$1,$2,1,$3,$4::jsonb)",
    [a, id, key, result],
  );
  expect(committed.proposalId).toBeTruthy();
  await db.exec("reset role;update private.ai_usage set last_call=now()-interval '1 minute'");
});

it("replays only the same owner's creation and never restores a deleted space", async () => {
  const requestId = crypto.randomUUID();
  const create = (id = requestId, name = "Pair") =>
    one<{id:string}>("public.relationship_action('create',$1::jsonb)", [
      JSON.stringify({name, type: "couple", requestId: id}),
    ]);
  await as(a);
  const first = await create();
  expect(await create()).toEqual(first);
  await expect(create(requestId,"Other")).rejects.toThrow("REQUEST_MISMATCH");
  expect(await create(crypto.randomUUID())).not.toEqual(first);
  await as(b);
  expect(await create()).not.toEqual(first);
  await expect(one("count(*) from private.space_create_requests")).rejects.toThrow();
  await as(a);
  await one("public.relationship_action('leave',$1::jsonb)", [
    JSON.stringify({relationshipId: first.id}),
  ]);
  await expect(create()).rejects.toThrow("FORBIDDEN");
});
