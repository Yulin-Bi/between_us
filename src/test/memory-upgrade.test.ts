import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { expect, it } from "vitest";

it("upgrades active 101 leases and a partial portrait cursor without replaying completed work", async () => {
  const db = new PGlite();
  const owner = crypto.randomUUID(),
    peer = crypto.randomUUID(),
    space = crypto.randomUUID();
  const files = readdirSync("supabase/migrations").sort();
  const migrate = async (file: string) =>
    db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  async function value<T>(sql: string, args: unknown[] = []) {
    return (await db.query<{ v: T }>(sql, args)).rows[0]?.v;
  }
  try {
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
    `);
    const cut = files.findIndex((f) => f.startsWith("202612140102_"));
    expect(cut).toBeGreaterThan(0);
    for (const file of files.slice(0, cut)) await migrate(file);
    await db.exec(`
      insert into auth.users(id) values('${owner}'),('${peer}');
      insert into public.relationships(id,created_by,name,type) values('${space}','${owner}','demo','friend');
      insert into public.relationship_members(relationship_id,user_id)
        values('${space}','${owner}'),('${space}','${peer}');
      update private.advice_runtime set introduced_at=now()-interval '5 days',
        window_hour=extract(hour from now() at time zone 'Asia/Shanghai')::int,window_minutes=60;
      update private.membership_epochs set changed_at=now()-interval '5 days';
      update private.advice_setting_epochs set changed_at=now()-interval '5 days';
      insert into private.profile_entries(owner_id,field,value) values('${owner}','care','私密问卷合成样本');
      insert into public.private_notes(owner_id,relationship_id,content,created_at)
        select '${owner}','${space}','synthetic note '||i,now()-make_interval(days=>i%2)
        from generate_series(1,13)i;
      insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
        select relationship_id,owner_id,id,revision,'upsert' from public.private_notes on conflict do nothing;
      update private.memory_consents set since_at=now()-interval '10 days',source_since='{}'
        where owner_id='${peer}' and purpose='source_memory';
      insert into public.personal_items(owner_id,kind,content,created_at)
        select '${peer}','memo','previously processed memo '||i,now()-make_interval(days=>i)
        from generate_series(1,5)i;
      insert into private.user_worker_state(user_id,last_memory_source_at,last_memory_source_table,
          last_memory_source_id,last_memory_consolidated_at,memory_consolidation_pending_through)
        select owner_id,created_at,'personal_items',id,now(),now()
        from public.personal_items where owner_id='${peer}' and content='previously processed memo 2';
      update public.personal_items set content='edited memo' where content='previously processed memo 5';
    `);
    type Lease = { id: string; token: string };
    const old = await value<Lease>("select public.claim_advice_job(50) v");
    const ctx = "select public.advice_job_context($1,$2) v";
    const params = [old.id, old.token];
    const previous = await value<{
      emotions: unknown[];
      confirmed_preferences: unknown[];
    }>(ctx, params);
    expect(previous.emotions).toHaveLength(13);
    expect(previous.confirmed_preferences).toHaveLength(1);

    for (const file of files.slice(cut)) await migrate(file);
    await expect(
      value(
        "select public.publish_evolved_relationship_advice($1,$2,'give_space','title','stale','{}') v",
        params,
      ),
    ).rejects.toThrow("STALE_CONTEXT");
    const current = await value<Lease>("select public.claim_advice_job(50) v");
    expect(current.id).not.toBe(old.id);
    const fresh = await value<{ emotions: unknown[] }>(ctx, [
      current.id,
      current.token,
    ]);
    expect(fresh.emotions).toHaveLength(10);
    expect(fresh).not.toHaveProperty("confirmed_preferences");
    expect(
      await value(
        "select count(*)::int v from private.advice_source_events where processed_at is null",
      ),
    ).toBe(13);
    const bundle = await value<{ memos: { content: string }[] }>(
      "select item v from jsonb_array_elements(public.list_cross_source_candidates()) item where item->>'user_id'=$1",
      [peer],
    );
    expect(bundle.memos.map((m) => m.content)).toEqual([
      "edited memo",
      "previously processed memo 1",
    ]);
  } finally {
    await db.close();
  }
}, 60_000);
