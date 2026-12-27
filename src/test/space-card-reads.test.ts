import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const db = new PGlite();
const [a, b, outsider, pair, solo, closed] = Array.from({ length: 6 }, () =>
  crypto.randomUUID(),
);
const migration = "202612150128_space_card_reads.sql";
const sql = (file: string) =>
  readFileSync("supabase/migrations/" + file, "utf8");
const as = (id: string) =>
  db.exec(`
  reset role; set role authenticated;
  select set_config('request.jwt.claim.sub','${id}',false);`);
async function value<T>(expr: string, params: unknown[] = []) {
  return (await db.query<{ v: T }>("select " + expr + " v", params)).rows[0].v;
}
type Card = {
  id: string;
  public_content: string;
  status: string;
  created_at: string;
};
function page(filter = "all", start?: string, end?: string, before?: Card) {
  return value<{ waiting: number | null; items: Card[] }>(
    "public.wish_card_page($1,$2,$3,$4,$5,$6)",
    [
      pair,
      filter,
      start ?? null,
      end ?? null,
      before?.created_at ?? null,
      before?.id ?? null,
    ],
  );
}
async function directory() {
  return value<{ spaces: { id: string }[]; cards: Record<string, unknown> }>(
    "public.space_directory()",
  );
}
const profiles = () =>
  db.query("select * from public.space_member_profiles($1)", [pair]);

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
    if (file > migration) break;
    await db.exec(sql(file));
  }
  await db.exec(sql(migration));
  await db.exec(`
    set plan_cache_mode = force_generic_plan;
    insert into auth.users(id) values ('${a}'),('${b}'),('${outsider}');
    insert into public.profiles(id,display_name,avatar,unlocked_avatars)
      values ('${b}','同伴',2,array[17])
      on conflict(id) do update set display_name='同伴',avatar=2,unlocked_avatars=array[17];
    insert into public.relationships(id,created_by,name,type,created_at) values
      ('${pair}','${a}','pair','friend','2026-01-02'),
      ('${solo}','${a}','solo','friend','2026-01-01'),
      ('${closed}','${a}','closed','friend','2026-01-03');
    insert into public.relationship_members(relationship_id,user_id) values
      ('${pair}','${a}'),('${pair}','${b}'),('${solo}','${a}'),('${closed}','${a}');
    update public.relationships set status='closed' where id='${closed}';
    insert into public.relationship_wish_cards
      (id,relationship_id,sender_id,recipient_id,public_content,status,kind,created_at) values
      (gen_random_uuid(),'${pair}','${b}','${a}','pending','sent','invitation','2026-03-31 16:00:00Z'),
      (gen_random_uuid(),'${pair}','${b}','${a}','message','sent','message','2026-04-01 15:59:59.999999Z'),
      (gen_random_uuid(),'${pair}','${a}','${b}','outgoing','sent','invitation','2026-04-01 16:00:00Z'),
      (gen_random_uuid(),'${pair}','${a}','${b}','withdrawn','withdrawn','invitation','2026-03-31 15:59:59Z'),
      (gen_random_uuid(),'${pair}','${b}','${outsider}','hidden','sent','invitation','2026-04-01 07:00:00Z');
    insert into public.relationship_wish_cards
      (id,relationship_id,sender_id,recipient_id,public_content,status,created_at)
      select gen_random_uuid(),'${pair}','${b}','${a}',i::text,'accepted','2025-12-31 16:00:00.000001Z'
        from generate_series(1,36)i;
  `);
}, 60_000);
afterAll(async () => {
  await db.close();
});

it("only exposes stable invoker reads to authenticated and preserves the old RPC", async () => {
  const { rows } = await db.query(`
    select prosecdef,provolatile,
      has_function_privilege('anon',oid,'execute') anonymous,
      has_function_privilege('authenticated',oid,'execute') allowed,
      has_function_privilege('service_role',oid,'execute') service
    from pg_proc where pronamespace='public'::regnamespace
      and proname in ('space_directory','space_member_profiles','wish_card_page')
  `);
  expect(rows).toHaveLength(3);
  for (const row of rows)
    expect(row).toEqual({
      prosecdef: false,
      provolatile: "s",
      anonymous: false,
      allowed: true,
      service: false,
    });
  await as(a);
  const result = await directory();
  expect(result.spaces.map((s) => s.id)).toEqual([solo, pair]);
  expect(result.cards).toEqual(
    await value("public.space_card_list($1)", [[pair, solo, closed]]),
  );
  expect(result.cards[pair]).toMatchObject({
    members: 2,
    received: 1,
    peerAvatar: 2,
  });
  expect((await profiles()).rows).toContainEqual({
    user_id: b,
    display_name: "同伴",
    avatar: 2,
  });
});

it("counts all incoming invitations independently from tab, date and page boundaries", async () => {
  await as(a);
  const day = await page(
    "received",
    "2026-04-01T00:00:00+08",
    "2026-04-02T00:00:00+08",
  );
  expect(day.waiting).toBe(1);
  expect(day.items.map((c) => c.public_content)).toEqual([
    "message",
    "pending",
  ]);
  expect(
    await page("sent", "2026-04-01T00:00:00+08", "2026-04-02T00:00:00+08"),
  ).toEqual({ waiting: 1, items: [] });
  expect(await page("sent")).toMatchObject({
    waiting: 1,
    items: [{ public_content: "outgoing" }, { status: "withdrawn" }],
  });
  const first = await page();
  expect(first.items).toHaveLength(16);
  const second = await page("all", undefined, undefined, first.items[14]);
  const third = await page("all", undefined, undefined, second.items[14]);
  expect(second.waiting).toBeNull();
  expect(third.waiting).toBeNull();
  const ids = [
    ...first.items.slice(0, 15),
    ...second.items.slice(0, 15),
    ...third.items,
  ].map((c) => c.id);
  expect(ids).toHaveLength(40);
  expect(ids).toEqual(
    await value(
      "(select array_agg(id order by created_at desc,id desc) from public.relationship_wish_cards where relationship_id=$1)",
      [pair],
    ),
  );
  await expect(page("unknown")).rejects.toThrow("INVALID_CARD_PAGE");
  await expect(page("all", "2026-03-31")).rejects.toThrow("INVALID_CARD_PAGE");
  await expect(
    value("public.wish_card_page($1,p_before_id=>$2)", [pair, solo]),
  ).rejects.toThrow("INVALID_CARD_PAGE");
});

it("rechecks membership, participants and closure without leaking a previous login", async () => {
  await as(b);
  expect((await page()).waiting).toBe(1);
  expect((await page()).items.some((c) => c.public_content === "hidden")).toBe(
    true,
  );
  const denied = async (id: string) => {
    await as(id);
    expect((await profiles()).rows).toEqual([]);
    expect(await page()).toEqual({ waiting: 0, items: [] });
    expect((await directory()).cards).not.toHaveProperty(pair);
  };
  await denied(outsider);
  expect(await directory()).toEqual({ spaces: [], cards: {} });
  await as(a);
  expect((await page()).items.some((c) => c.public_content === "hidden")).toBe(
    false,
  );
  await db.exec(`reset role;
    delete from public.relationship_members where relationship_id='${pair}' and user_id='${b}';`);
  await denied(b);
  await as(a);
  expect((await directory()).cards[pair]).toMatchObject({
    members: 1,
    peerAvatar: null,
  });
  expect((await profiles()).rows).toHaveLength(1);
  await db.exec(
    `reset role; update public.relationships set status='closed' where id='${pair}'`,
  );
  await denied(a);
});
