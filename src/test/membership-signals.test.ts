import { PGlite } from "@electric-sql/pglite";
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

it("144 signals both members without publishing membership keys or keeping an event log", async () => {
  const db = new PGlite();
  const [a, b, outsider, companion, space] = Array.from({ length: 5 }, () =>
    crypto.randomUUID(),
  );
  const values = async (sql: string) =>
    (await db.query<Record<string, unknown>>(sql)).rows;
  try {
    await db.exec(`
      create role anon; create role authenticated; create role service_role bypassrls;
      create schema private; create schema auth;
      create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as $$
        select current_setting('request.jwt.claim.sub')::uuid
      $$;
      grant usage on schema auth to authenticated;
      create function private.mango_companion_id() returns uuid language sql immutable as $$
        select '${companion}'::uuid
      $$;
      create table public.relationship_members (
        relationship_id uuid, user_id uuid references auth.users on delete cascade,
        primary key (relationship_id, user_id)
      );
      create publication supabase_realtime for table public.relationship_members;
      insert into auth.users values ('${a}'), ('${b}'), ('${outsider}'), ('${companion}');
      insert into public.relationship_members values ('${space}', '${a}');
    `);
    await db.exec(readFileSync("supabase/migrations/202612150144_membership_signals.sql", "utf8"));
    expect(await values("select tablename from pg_publication_tables where pubname='supabase_realtime'"))
      .toEqual([{ tablename: "membership_signals" }]);
    await db.exec(`
      create table public.proposal_votes(proposal_id uuid, user_id uuid, primary key(proposal_id,user_id));
      create table public.wish_card_replies(id uuid primary key);
      create table public.relationship_advice(id uuid primary key);
      create table public.negotiations(id uuid primary key);
      alter publication supabase_realtime add table public.proposal_votes,
        public.wish_card_replies, public.relationship_advice, public.negotiations;
    `);
    await db.exec(readFileSync("supabase/migrations/202612150145_realtime_publication.sql", "utf8"));
    expect(await values("select tablename from pg_publication_tables where pubname='supabase_realtime' order by tablename"))
      .toEqual([{ tablename: "membership_signals" }, { tablename: "negotiations" }]);
    expect(await values("select 1 from public.proposal_votes")).toEqual([]);
    await db.exec(`insert into public.relationship_members values ('${space}', '${b}')`);
    const signals = "select id, user_id from public.membership_signals order by user_id";
    const original = await values(signals);
    expect(original).toHaveLength(2);
    for (const user of [a, b, outsider]) {
      await db.exec(`set role authenticated; set request.jwt.claim.sub = '${user}'`);
      const rows = await values("select * from public.membership_signals");
      expect(rows).toHaveLength(user === outsider ? 0 : 1);
      for (const row of rows) {
        expect(row).toEqual({ id: expect.any(String), user_id: user, changed_at: expect.any(Date) });
        expect([a, b, space]).not.toContain(row.id);
      }
      await expect(db.exec("delete from public.membership_signals")).rejects.toThrow();
      await expect(db.exec("update public.membership_signals set changed_at=now()")).rejects.toThrow();
      await db.exec("reset role");
    }
    await db.exec(`
      update public.membership_signals set changed_at = '2000-01-01';
      delete from public.relationship_members where user_id = '${b}';
    `);
    expect(await values(signals)).toEqual(original);
    expect(await values("select 1 from public.membership_signals where changed_at = '2000-01-01'")).toEqual([]);
    await db.exec(`
      insert into public.relationship_members values ('${space}', '${companion}');
      delete from auth.users where id = '${a}';
    `);
    expect(await values("select user_id from public.membership_signals")).toEqual([{ user_id: b }]);
  } finally {
    await db.close();
  }
}, 30_000);
