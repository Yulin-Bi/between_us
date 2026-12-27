import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const db = new PGlite();
const [a, b, outsider, pair, solo] = Array.from({ length: 5 }, () =>
  crypto.randomUUID(),
);
const migration = "202612140126_space_preview_plans.sql";
const sql = (file: string) =>
  readFileSync("supabase/migrations/" + file, "utf8");

async function boundaries() {
  return (
    await db.query(`
    select oid, proname, proowner, proacl::text, proconfig, prosecdef, provolatile
    from pg_proc where oid in (
      'private.space_badges(uuid[],boolean)'::regprocedure,
      'public.space_home(uuid)'::regprocedure,
      'public.space_card_list(uuid[])'::regprocedure,
      'public.agenda_clock(uuid)'::regprocedure
    ) order by oid`)
  ).rows;
}

async function preview(user: string) {
  await db.exec(`reset role; set role authenticated;
    select set_config('request.jwt.claim.sub','${user}',false);`);
  // Exercise the clock inside a SECURITY DEFINER and directly under user RLS.
  return (
    await db.query<{
      home: unknown;
      cards: Record<string, unknown>;
      legacy: unknown;
      clock: string | null;
    }>(
      `
      select public.space_home($1) as home,
             public.space_card_list($2) as cards,
             public.space_cards($2) as legacy,
             public.agenda_clock($1) as clock`,
      [pair, [pair, solo, pair]],
    )
  ).rows[0];
}

const prior = new Map<string, Awaited<ReturnType<typeof preview>>>();
let grants: Awaited<ReturnType<typeof boundaries>>;

beforeAll(async () => {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file >= migration) break;
    await db.exec(sql(file));
  }
  await db.exec(`
    insert into auth.users(id) values ('${a}'),('${b}'),('${outsider}');
    insert into public.relationships(id,created_by,name,type) values
      ('${pair}','${a}','pair','friend'),('${solo}','${a}','solo','friend');
    insert into public.relationship_members(relationship_id,user_id) values
      ('${pair}','${a}'),('${pair}','${b}'),('${solo}','${a}');
    insert into public.private_notes(relationship_id,owner_id,content)
      values ('${pair}','${a}','private');
    insert into public.negotiations(relationship_id,created_by,topic,status,expires_at)
      values ('${pair}','${b}','waiting','INVITED',now()+interval '1 day');
    with cards as (
      insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status)
      values (gen_random_uuid(),'${pair}','${b}','${a}','shared','accepted'),
             (gen_random_uuid(),'${pair}','${b}','${outsider}','peer only','accepted')
      returning id,relationship_id,public_content
    )
    insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done)
      select id,relationship_id,public_content,true from cards;
  `);
  grants = await boundaries();
  for (const user of [a, b, outsider]) prior.set(user, await preview(user));
  await db.exec("reset role");
  await db.exec(sql(migration));
  // Deterministically exercise plan reuse, independent of planner cost estimates.
  await db.exec("set plan_cache_mode = force_generic_plan");
}, 60000);

afterAll(async () => {
  await db.close();
});

it("preserves function identities, owners, grants, search paths, security modes and volatility", async () => {
  expect(grants).toHaveLength(4);
  expect(await boundaries()).toEqual(grants);
});

it("returns the same authorized previews and clocks across accounts on one connection", async () => {
  for (const user of [a, b, outsider, b, a, outsider]) {
    expect(await preview(user)).toEqual(prior.get(user));
  }
  expect(prior.get(a)).toMatchObject({
    home: {
      emotionCount: 1,
      alerts: 1,
      items: [{ title: "shared", mine: false, peer: true }],
    },
  });
  expect(prior.get(b)).toMatchObject({ home: { emotionCount: 0, alerts: 0 } });
  expect(prior.get(outsider)).toEqual({
    home: null,
    cards: {},
    legacy: {},
    clock: null,
  });
});

it("observes new revisions, membership removal and space closure with a warm plan", async () => {
  const before = await preview(b);
  await db.exec(`reset role;
    update public.lightweight_agreements set recipient_done=true where relationship_id='${pair}';`);
  const changed = await preview(b);
  expect(changed.clock).not.toEqual(before.clock);
  expect(changed.home).toMatchObject({ items: [], clock: changed.clock });
  await db.exec(`reset role;
    delete from public.relationship_members where relationship_id='${pair}' and user_id='${b}';`);
  expect(await preview(b)).toEqual({
    home: null,
    cards: {},
    legacy: {},
    clock: null,
  });
  expect((await preview(a)).home).toMatchObject({
    members: 1,
    emotionCount: 1,
  });
  await db.exec(
    `reset role; update public.relationships set status='closed' where id='${pair}';`,
  );
  const closed = await preview(a);
  expect(closed.home).toBeNull();
  expect(closed.clock).toBeNull();
  expect(Object.keys(closed.cards)).toEqual([solo]);
});
