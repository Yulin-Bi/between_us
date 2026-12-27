import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { expect, it } from "vitest";

const migration = "202612140117_retire_shared_tasks.sql";
const sql = (file: string) => readFileSync("supabase/migrations/" + file, "utf8");

it("117 refuses data and unknown dependencies, then preserves the 116 agreement pages", async () => {
  const db = new PGlite();
  const [a, b, space, topic, proposal, card] = Array.from({ length: 6 }, () =>
    crypto.randomUUID(),
  );
  try {
    await db.exec(`
      create role anon; create role authenticated; create role service_role bypassrls;
      create schema auth;
      create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
      create function auth.uid() returns uuid language sql stable as $$
        select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
      $$;
      grant usage on schema auth to authenticated;
      grant execute on function auth.uid() to authenticated;
    `);
    for (const file of readdirSync("supabase/migrations").sort()) {
      if (file >= migration) break;
      await db.exec(sql(file));
    }
    // Keep the two visible rows at the same timestamp to exercise origin as a
    // cursor tie-breaker. Fixtures only exist inside this in-memory database.
    await db.exec(`
      insert into auth.users(id) values('${a}'),('${b}');
      insert into public.relationships(id,created_by,name,type) values('${space}','${a}','pair','friend');
      insert into public.relationship_members(relationship_id,user_id) values('${space}','${a}'),('${space}','${b}');
      insert into public.negotiations(id,relationship_id,created_by,topic,status)
        values('${topic}','${space}','${a}','weekend','AGREED');
      insert into public.proposals(id,negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status)
        values('${proposal}','${topic}','${space}',1,'walk','','','[{"title":"step"}]','agreed');
      insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
        values('${card}','${space}','${a}','${b}','invite','accepted','invitation');
      insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done,recipient_done)
        values('${card}','${space}','invite',false,true);
      insert into public.shared_tasks(relationship_id,proposal_id,task_index,title)
        values('${space}','${proposal}',1,'history');
      select set_config('request.jwt.claim.sub','${a}',false);
    `);
    const upgrade = sql(migration);
    await expect(db.exec(upgrade)).rejects.toThrow("RETIRED_TABLE_HAS_DATA");
    await db.exec("rollback");
    expect((await db.query("select title from public.shared_tasks")).rows).toEqual([
      { title: "history" },
    ]);
    await db.exec(`
      delete from public.shared_tasks;
      create view public.legacy_dependency as select id from public.shared_tasks;
    `);
    await expect(db.exec(upgrade)).rejects.toThrow(/depend/i);
    await db.exec("rollback");
    expect((await db.query("select * from public.legacy_dependency")).rows).toEqual([]);
    await db.exec("drop view public.legacy_dependency");

    const pages = async () => {
      await db.exec("set role authenticated");
      const result = await db.query<{
        first: { items: { origin: string }[] };
        second: { items: { origin: string }[] };
      }>(`
        with first as (
          select public.list_relationship_agreements('${space}','all',p_limit=>1) as page
        )
        select page as first, public.list_relationship_agreements('${space}','all',
          (page#>>'{items,0,created_at}')::timestamptz,page#>>'{items,0,origin}',
          (page#>>'{items,0,id}')::uuid,1) as second from first
      `);
      await db.exec("reset role");
      return result.rows[0];
    };
    const before = await pages();
    expect(before.first.items.map((i) => i.origin)).toEqual(["negotiation"]);
    expect(before.second.items.map((i) => i.origin)).toEqual(["card"]);
    // The upgrade file and 019 can come from checkouts with different line endings.
    await db.exec(upgrade.replace(/\r?\n/g, "\r\n"));
    expect(await pages()).toEqual(before);
  } finally {
    await db.close();
  }
}, 60000);
