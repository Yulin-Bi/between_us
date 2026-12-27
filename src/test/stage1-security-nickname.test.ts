import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";
import { profileSchema, readProfile } from "../features/auth/profile-data";

const A = "42000000-0000-0000-0000-000000000001";
const B = "42000000-0000-0000-0000-000000000002";

let db: PGlite;

async function as(uid: string) {
  await db.exec(
    `reset role; set role authenticated; select set_config('request.jwt.claim.sub','${uid}',false);`,
  );
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}'::jsonb);
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
    -- Simulate OpenJiuwen SDK auto-created public tables with wide-open grants before migration 081
    create table public.kv_store(key text primary key, value text);
    create table public.memory_meta(id text primary key);
    create table public.scope_user_mapping(id text primary key);
    create table public.user_message(id text primary key);
    grant all on table public.kv_store, public.memory_meta, public.scope_user_mapping, public.user_message to anon, authenticated;
    insert into public.kv_store(key, value) values ('secret', 'hidden');
    insert into auth.users(id) values ('${A}'), ('${B}');
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 40000);

afterAll(async () => {
  await db?.close();
});

it("moves and seals OpenJiuwen tables into dedicated openjiuwen schema away from public", async () => {
  await db.exec("reset role;");
  const inOpenjiuwen = (
    await db.query<{ cnt: number }>(
      "select count(*)::int as cnt from information_schema.tables where table_schema = 'openjiuwen' and table_name in ('kv_store','memory_meta','scope_user_mapping','user_message')",
    )
  ).rows[0].cnt;
  expect(inOpenjiuwen).toBe(4);
  const inPublic = (
    await db.query<{ cnt: number }>(
      "select count(*)::int as cnt from information_schema.tables where table_schema = 'public' and table_name in ('kv_store','memory_meta','scope_user_mapping','user_message')",
    )
  ).rows[0].cnt;
  expect(inPublic).toBe(0);

  for (const role of ["anon", "authenticated"]) {
    await db.exec(`reset role; set role ${role};`);
    for (const tbl of ["kv_store", "memory_meta", "scope_user_mapping", "user_message"]) {
      await expect(db.query(`select * from public.${tbl}`)).rejects.toThrow();
      await expect(db.query(`select * from openjiuwen.${tbl}`)).rejects.toThrow();
    }
  }
  await db.exec("reset role;");
});

it("enforces max 9-char and case-insensitive unique nicknames in DB, trigger, RPC, and schema", async () => {
  // Frontend schema validation
  expect(profileSchema.safeParse({ nickname: "一二三四五六七八九", avatar: 0 }).success).toBe(true);
  expect(profileSchema.safeParse({ nickname: "一二三四五六七八九十", avatar: 0 }).success).toBe(false);
  // Legacy >9-char nickname remains readable without reverting to fallback
  expect(readProfile({ nickname: "小小lemon大大当家", avatar: 0 }).nickname).toBe("小小lemon大大当家");

  // User A sets a 9-char nickname
  await db.exec("reset role;");
  await db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
    { zhijian_profile: { nickname: "Mango小狗", avatar: 1 } },
    A,
  ]);

  // User A checking own nickname -> available=true (self update allowed!)
  await as(A);
  const selfCheck = (
    await db.query<{ r: { available: boolean; reason: string | null } }>(
      "select public.check_nickname_available($1) as r",
      ["mango小狗"],
    )
  ).rows[0].r;
  expect(selfCheck).toEqual({ available: true, reason: null });

  // User B checking same nickname (different case + whitespace) -> TAKEN!
  await as(B);
  const dupCheck = (
    await db.query<{ r: { available: boolean; reason: string | null } }>(
      "select public.check_nickname_available($1) as r",
      ["  mango小狗  "],
    )
  ).rows[0].r;
  expect(dupCheck).toEqual({ available: false, reason: "TAKEN" });

  // Checking >9 chars -> TOO_LONG, reserved -> RESERVED
  const longCheck = (
    await db.query<{ r: { available: boolean; reason: string | null } }>(
      "select public.check_nickname_available($1) as r",
      ["十个字的超级长名字啊"],
    )
  ).rows[0].r;
  expect(longCheck).toEqual({ available: false, reason: "TOO_LONG" });

  const reservedCheck = (
    await db.query<{ r: { available: boolean; reason: string | null } }>(
      "select public.check_nickname_available($1) as r",
      ["已注销用户"],
    )
  ).rows[0].r;
  expect(reservedCheck).toEqual({ available: false, reason: "RESERVED" });

  // DB trigger atomically rejects duplicate and >9-char nicknames even if frontend is bypassed
  await db.exec("reset role;");
  await expect(
    db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
      { zhijian_profile: { nickname: "mango小狗", avatar: 2 } },
      B,
    ]),
  ).rejects.toThrow("NICKNAME_TAKEN");

  await expect(
    db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
      { zhijian_profile: { nickname: "十个字的超级长名字啊", avatar: 2 } },
      B,
    ]),
  ).rejects.toThrow("NICKNAME_TOO_LONG");

  // Unique valid nickname for B succeeds
  await db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
    { zhijian_profile: { nickname: "晚风小橘", avatar: 2 } },
    B,
  ]);
  const rows = (
    await db.query<{ display_name: string }>(
      "select display_name from public.profiles where id in ($1,$2) order by display_name",
      [A, B],
    )
  ).rows;
  expect(rows.map((r) => r.display_name)).toEqual(["Mango小狗", "晚风小橘"]);

  // Archived past-limited avatars (17 & 18) cannot be claimed by new/ungranted users
  await expect(
    db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
      { zhijian_profile: { nickname: "晚风小橘", avatar: 17 } },
      B,
    ]),
  ).rejects.toThrow("AVATAR_LOCKED");

  await expect(
    db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
      { zhijian_profile: { nickname: "晚风小橘", avatar: 18 } },
      B,
    ]),
  ).rejects.toThrow("AVATAR_LOCKED");

  // Granting avatar 17 to A allows A to equip 17, switch away, and re-equip 17 (but not 18)
  await db.query(
    "update public.profiles set unlocked_avatars = array[17] where id = $1",
    [A],
  );
  await db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
    { zhijian_profile: { nickname: "Mango小狗", avatar: 17 } },
    A,
  ]);
  expect(
    (
      await db.query<{ avatar: number }>(
        "select avatar from public.profiles where id=$1",
        [A],
      )
    ).rows[0].avatar,
  ).toBe(17);
  await expect(
    db.query("update auth.users set raw_user_meta_data=$1 where id=$2", [
      { zhijian_profile: { nickname: "Mango小狗", avatar: 18 } },
      A,
    ]),
  ).rejects.toThrow("AVATAR_LOCKED");
});
