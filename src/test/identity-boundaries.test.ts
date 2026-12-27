import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

let db: PGlite;
const id = () => crypto.randomUUID();
const legacy = {
  owner: id(),
  other: id(),
  rid: id(),
  fresh: id(),
  oldCode: "2345-6789",
};

async function root() {
  await db.exec(
    "reset role; reset request.jwt.claim.sub; reset request.headers",
  );
}
async function actor(uid: string, expected?: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query(
    "select set_config('request.jwt.claim.sub',$1,false), set_config('request.headers',$2,false)",
    [uid, JSON.stringify({ "x-expected-user-id": expected })],
  );
}
async function value<T = unknown>(sql: string, ...args: unknown[]) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}
async function register() {
  await root();
  const uid = id();
  await db.query("insert into auth.users(id) values($1)", [uid]);
  return uid;
}
const action = (kind: string, payload: object) =>
  value<{ id: string; shortCode: string }>(
    "select public.relationship_action($1,$2) v",
    kind,
    payload,
  );
const invite = (rid: string) =>
  action("invite", {
    relationshipId: rid,
    tokenHash: (id() + id()).replaceAll("-", ""),
  });
const create = () => action("create", { name: "synthetic", type: "friend" });
const request = () =>
  value<string>("select public.request_account_deletion()::text v");
const withdraw = () => db.query("select public.withdraw_account_deletion()");
async function execute(uid: string) {
  await root();
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 second' where user_id=$1",
    [uid],
  );
  await db.exec("set role service_role");
  await db.query("select public.execute_account_deletion($1)", [uid]);
}
const complete = (uid: string) =>
  db.query("select public.complete_account_deletion($1)", [uid]);

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}',
      email text, banned_until timestamptz);
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  const target = "202612140096_identity_boundaries.sql";
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file >= target) break;
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  // A pre-040 relationship can have epoch 2 after losing a member.
  // Preserve a real never-paired space as a negative control.
  await db.query("insert into auth.users(id) values($1),($2)", [
    legacy.owner,
    legacy.other,
  ]);
  await db.query(
    `insert into public.relationships(id,created_by,name,type)
      values($1,$3,'old','friend'),($2,$3,'new','friend')`,
    [legacy.rid, legacy.fresh, legacy.owner],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$3),($2,$3)",
    [legacy.rid, legacy.fresh, legacy.owner],
  );
  await db.query(
    `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content)
    values(gen_random_uuid(),$1,$2,$3,'old card')`,
    [legacy.rid, legacy.owner, legacy.other],
  );
  await db.query(
    `insert into public.relationship_invites(relationship_id,created_by,token_hash,short_code,expires_at)
    values($1,$2,repeat('a',64),$3,now()+interval '1 hour')`,
    [legacy.rid, legacy.owner, legacy.oldCode],
  );
  await db.exec(readFileSync("supabase/migrations/" + target, "utf8"));
}, 45000);
afterAll(async () => {
  await db?.close();
});

it("seals historical singletons, revokes pending links and codes, and preserves first invitations", async () => {
  const next = await register();
  await actor(legacy.owner);
  const locked = (rid: string) =>
    value("select pairing_locked v from public.relationships where id=$1", rid);
  expect(await locked(legacy.rid)).toBe(true);
  expect(await locked(legacy.fresh)).toBe(false);
  expect(
    await value(
      "select public_content v from public.relationship_wish_cards where relationship_id=$1",
      legacy.rid,
    ),
  ).toBe("old card");
  await expect(invite(legacy.rid)).rejects.toThrow("SPACE_PAIRING_LOCKED");
  const fresh = await invite(legacy.fresh);
  await actor(next);
  await expect(action("accept", { shortCode: legacy.oldCode })).rejects.toThrow(
    "INVITE_EXPIRED_OR_USED",
  );
  await expect(action("accept", { tokenHash: "a".repeat(64) })).rejects.toThrow(
    "INVITE_EXPIRED_OR_USED",
  );
  expect((await action("accept", { shortCode: fresh.shortCode })).id).toBe(
    legacy.fresh,
  );
  expect(
    await value(
      "select count(*)::int v from public.relationship_wish_cards where relationship_id=$1",
      legacy.rid,
    ),
  ).toBe(0);
});

it("a departing peer without a contribution cannot leave a share open to the next person", async () => {
  const a = await register(),
    b = await register(),
    c = await register(),
    n = id(),
    agreed = id();
  await actor(a);
  const rid = (await create()).id;
  const { shortCode } = await invite(rid);
  await actor(b);
  await action("accept", { shortCode });
  await actor(a);
  await db.query(
    "insert into public.private_notes(relationship_id,content) values($1,'keep')",
    [rid],
  );
  const negotiate = (kind: string, args: object) =>
    db.query("select public.negotiation_action($1,$2)", [kind, args]);
  await negotiate("start", {
    requestId: n,
    relationshipId: rid,
    topic: "original pair",
  });
  await actor(b);
  await negotiate("join", { negotiationId: n, version: 1 });
  await actor(a);
  await db.query("select public.set_negotiation_share_brief($1,true)", [n]);
  await negotiate("approve", {
    negotiationId: n,
    version: 1,
    brief: "original sharing",
    consent: true,
  });
  await root();
  await db.query(
    `insert into public.negotiations(id,relationship_id,created_by,topic,status)
    values ($1,$2,$3,'previous agreement','AGREED')`,
    [agreed, rid, b],
  );
  await db.query(
    `insert into public.proposals(negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status)
    values($1,$2,1,'prior proposal','details','rationale','[]','agreed')`,
    [agreed, rid],
  );
  await actor(b);
  await request();
  await execute(b);
  await complete(b);
  await actor(a);
  await expect(invite(rid)).rejects.toThrow("SPACE_PAIRING_LOCKED");
  expect(
    await value("select status v from public.negotiations where id=$1", n),
  ).toBe("CANCELLED");
  expect(
    await value(
      "select private_draft v from public.negotiation_contributions where negotiation_id=$1",
      n,
    ),
  ).toBe("original sharing");
  expect(
    await value(
      "select title v from public.proposals where negotiation_id=$1",
      agreed,
    ),
  ).toBe("prior proposal");
  expect(
    await value(
      "select content v from public.private_notes where relationship_id=$1",
      rid,
    ),
  ).toBe("keep");
  const fresh = (await create()).id;
  const freshInvite = await invite(fresh);
  await actor(c);
  await action("accept", { shortCode: freshInvite.shortCode });
  for (const table of [
    "negotiations",
    "proposals",
    "relationship_members",
    "private_notes",
  ])
    expect(
      await value(
        `select count(*)::int v from public.${table} where relationship_id=$1`,
        rid,
      ),
    ).toBe(0);
  await expect(
    db.query("select public.get_negotiation_detail($1)", [n]),
  ).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query("select public.get_peer_shared_brief($1)", [n]),
  ).rejects.toThrow("FORBIDDEN");
  await root();
  await expect(
    db.query(
      "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
      [rid, c],
    ),
  ).rejects.toThrow("SPACE_PAIRING_LOCKED");
});

it("retains the first deadline, checks the optional expected actor and rejects a premature completion", async () => {
  const uid = await register();
  await actor(uid, id());
  await expect(request()).rejects.toThrow("ACCOUNT_CHANGED");
  await actor(uid, uid);
  const first = await request();
  expect(await request()).toEqual(first);
  await db.query(
    "insert into public.personal_items(kind,content) values('memo','grace')",
  );
  await root();
  await expect(complete(uid)).rejects.toThrow("DELETION_NOT_DUE");
  await actor(uid, id());
  await expect(withdraw()).rejects.toThrow("ACCOUNT_CHANGED");
  await actor(uid);
  await withdraw();
  await withdraw();
  expect(
    await value("select count(*)::int v from public.deletion_requests"),
  ).toBe(0);
});

it("blocks writes while ban retries and after completion, without blocking other accounts", async () => {
  const uid = await register(),
    other = await register();
  await actor(uid);
  await db.query(
    "insert into public.profiles(id,display_name,avatar) values($1,'former',2)",
    [uid],
  );
  await request();
  await execute(uid);
  for (const phase of ["executing", "completed"]) {
    await actor(uid);
    await expect(
      db.query(
        "insert into public.personal_items(kind,content) values('memo','late')",
      ),
    ).rejects.toThrow("DELETION_IN_PROGRESS");
    await expect(create()).rejects.toThrow("DELETION_IN_PROGRESS");
    await expect(
      db.query("update public.profiles set display_name='reopen' where id=$1", [
        uid,
      ]),
    ).rejects.toThrow("DELETION_IN_PROGRESS");
    await expect(request()).rejects.toThrow("DELETION_IN_PROGRESS");
    await expect(withdraw()).rejects.toThrow("DELETION_IN_PROGRESS");
    await actor(other);
    await db.query(
      "insert into public.personal_items(kind,content) values('memo','other')",
    );
    await root();
    await expect(
      db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
        { zhijian_profile: { nickname: "late" } },
        uid,
      ]),
    ).rejects.toThrow("DELETION_IN_PROGRESS");
    await db.exec("set role service_role");
    await db.query("select public.execute_account_deletion($1)", [uid]);
    await complete(uid);
    await root();
    expect(
      await value(
        "select completed v from private.account_deletion_fences where user_id=$1",
        uid,
      ),
    ).toBe(true);
    expect(
      await value(
        "select count(*)::int v from public.personal_items where owner_id=$1",
        uid,
      ),
    ).toBe(0);
    expect(
      await value(
        "select count(*)::int v from public.personal_items where owner_id=$1",
        other,
      ),
    ).toBe(phase === "executing" ? 1 : 2);
    expect(
      await value(
        "select display_name v from public.profiles where id=$1",
        uid,
      ),
    ).toBe("已注销用户");
  }
});

it.each(["unchanged", "edited", "deleted"])(
  "restores only valid archived authorizations on withdrawal (%s)",
  async (mode) => {
    const uid = await register(),
      memo = id(),
      memory = id();
    await actor(uid);
    await db.query(
      "insert into public.personal_items(id,kind,content) values($1,'memo','source')",
      [memo],
    );
    await root();
    await db.query(
      `insert into private.memory_units(id,scope_type,owner_id,memory_type,content,
    confirmation_state,lifecycle_state,authorization_snapshot) values($1,'personal',$2,'pattern','portrait',
    'confirmed','active',private.memory_source_authorization('personal_items',$3))`,
      [memory, uid, memo],
    );
    await db.query(
      `insert into private.memory_sources(memory_id,source_table,source_id,source_version)
    values($1,'personal_items',$2,1)`,
      [memory, memo],
    );
    await actor(uid);
    const archived = () =>
      value(
        "select jsonb_array_length(public.personal_portraits(true,null,null,$1)->'memories') v",
        memory,
      );
    await db.query("select public.manage_memory($1,'archive')", [memory]);
    expect(await archived()).toBe(1);
    await request();
    if (mode === "edited")
      await db.query(
        "update public.personal_items set content='changed' where id=$1",
        [memo],
      );
    if (mode === "deleted")
      await db.query("delete from public.personal_items where id=$1", [memo]);
    await withdraw();
    expect(await archived()).toBe(mode === "unchanged" ? 1 : 0);
    const restore = db.query("select public.manage_memory($1,'restore')", [
      memory,
    ]);
    if (mode === "unchanged") await restore;
    else await expect(restore).rejects.toThrow("STALE_CONTEXT");
  },
);

it("enforces reserved names in both profile write paths while retaining ordinary updates", async () => {
  const uid = await register();
  for (const nickname of ["已注销用户", "知间朋友"]) {
    await actor(uid);
    expect(
      await value(
        "select public.check_nickname_available($1)->>'reason' v",
        nickname,
      ),
    ).toBe("RESERVED");
    await expect(
      db.query("insert into public.profiles(id,display_name) values($1,$2)", [
        uid,
        nickname,
      ]),
    ).rejects.toThrow("NICKNAME_RESERVED");
    await root();
    await expect(
      db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
        { zhijian_profile: { nickname } },
        uid,
      ]),
    ).rejects.toThrow("NICKNAME_RESERVED");
  }
  await actor(uid);
  await db.query(
    "insert into public.profiles(id,display_name) values($1,'initial')",
    [uid],
  );
  await expect(
    db.query(
      "update public.profiles set display_name=' 已注销用户 ' where id=$1",
      [uid],
    ),
  ).rejects.toThrow("NICKNAME_RESERVED");
  expect(
    await value(
      "update public.profiles set display_name='new' where id=$1 returning display_name v",
      uid,
    ),
  ).toBe("new");
});
