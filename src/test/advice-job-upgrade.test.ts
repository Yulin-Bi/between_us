import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { expect, it } from "vitest";

it("moves populated 116 advice windows without reviving legacy questionnaire grants", async () => {
  const db = new PGlite();
  const owner = crypto.randomUUID(),
    peer = crypto.randomUUID(),
    space = crypto.randomUUID();
  const legacy = crypto.randomUUID(),
    orphan = crypto.randomUUID(),
    historical = crypto.randomUUID();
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
    const base = files.findIndex((f) => f.startsWith("202612140116_"));
    const cut = files.indexOf("202612140120_advice_job_inputs.sql");
    expect(base).toBeGreaterThan(0);
    expect(cut).toBeGreaterThan(base);
    for (const file of files.slice(0, base + 1)) await migrate(file);
    await db.exec(`
      insert into auth.users(id) values('${owner}'),('${peer}');
      insert into public.relationships(id,created_by,name,type) values('${space}','${owner}','demo','friend');
      insert into public.relationship_members(relationship_id,user_id)
        values('${space}','${owner}'),('${space}','${peer}');
      update private.advice_runtime set introduced_at=now()-interval '5 days',
        window_hour=extract(hour from now() at time zone 'Asia/Shanghai')::int,window_minutes=60;
      update private.membership_epochs set changed_at=now()-interval '5 days';
      update private.advice_setting_epochs set changed_at=now()-interval '5 days';
      insert into public.private_notes(owner_id,relationship_id,content,created_at)
        select '${owner}','${space}','synthetic note '||i,now()-make_interval(days=>i%2)
        from generate_series(1,3)i;
      insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
        select relationship_id,owner_id,id,revision,'upsert' from public.private_notes on conflict do nothing;
    `);
    const current = await value<{ id: string; token: string }>(
      "select public.claim_advice_job() v",
    );
    const params = [current.id, current.token];
    const context = "select public.advice_job_context($1,$2) v";
    const original = await value(context, params);
    const expected = await value(
      `select to_jsonb(j)||(to_jsonb(s)-'preference_version') v
      from private.advice_jobs j join private.advice_input_snapshots s using(id) where j.id=$1`,
      [current.id],
    );

    // Exercise a still-matching legacy grant and both kinds of job without inputs.
    await db.exec(`
      insert into private.advice_jobs(id,relationship_id,owner_id,target_id,setting_epoch,membership_epoch,
        source_epoch,target_epoch,sources,event_ids,status)
      select attempt.id,relationship_id,owner_id,target_id,setting_epoch,membership_epoch,
        source_epoch,target_epoch,sources,event_ids,attempt.state
      from private.advice_jobs j cross join (values ('${legacy}'::uuid,'running'),('${orphan}'::uuid,'running'),
        ('${historical}'::uuid,'failed')) attempt(id,state) where j.id='${current.id}';
      insert into private.advice_input_snapshots(id,owner_id,relationship_id,window_start,window_end,
        scope_since,recipient_epoch,policy_version,runtime_snapshot,policy_hash,memory_snapshot,preference_version)
      select '${legacy}',owner_id,relationship_id,window_start-interval '1 day',window_end,
        scope_since,recipient_epoch,policy_version,runtime_snapshot,policy_hash,memory_snapshot,
        coalesce((select version from private.memory_consents where owner_id='${owner}'
          and relationship_id is null and purpose='profile_memory'),0)
      from private.advice_input_snapshots where id='${current.id}';
    `);
    const oldToken = await value<string>(
      "select token v from private.advice_jobs where id=$1",
      [legacy],
    );
    const valid = "select private.advice_input_valid($1,$2) v";
    expect(await value(valid, [legacy, oldToken])).toBe(true);
    for (const file of files.slice(base + 1, cut)) await migrate(file);

    // Mismatched ownership must abort the whole migration and keep the old inputs.
    const changeOwner = (id: string) =>
      db.query(
        "update private.advice_input_snapshots set owner_id=$1 where id=$2",
        [id, current.id],
      );
    await changeOwner(peer);
    await expect(migrate(files[cut])).rejects.toThrow("ADVICE_INPUT_MISMATCH");
    await db.exec("rollback");
    await changeOwner(owner);
    // A Windows checkout may use different line endings than the existing functions.
    await db.exec(
      readFileSync("supabase/migrations/" + files[cut], "utf8").replace(
        /\r?\n/g,
        "\r\n",
      ),
    );
    expect(
      await value("select to_regclass('private.advice_input_snapshots') v"),
    ).toBeNull();
    expect(
      await value(`select relrowsecurity and not exists(
      select from unnest(array['anon','authenticated','service_role']) r
      where has_table_privilege(r,'private.advice_jobs','SELECT')) v
      from pg_class where oid='private.advice_jobs'::regclass`),
    ).toBe(true);
    expect(
      await value(
        "select to_jsonb(j) v from private.advice_jobs j where id=$1",
        [current.id],
      ),
    ).toEqual(expected);
    expect(
      await value(
        `select status='failed' and window_start is null v
      from private.advice_jobs where id=$1`,
        [historical],
      ),
    ).toBe(true);
    expect(
      await value(
        `select status='failed' and window_start is not null v
      from private.advice_jobs where id=$1`,
        [legacy],
      ),
    ).toBe(true);
    expect(await value(valid, [legacy, oldToken])).toBe(false);
    expect(
      await value(
        `select status='invalid' and not private.advice_input_valid(id,token) v
         from private.advice_jobs where id=$1`,
        [orphan],
      ),
    ).toBe(true);
    await expect(value(context, [legacy, oldToken])).rejects.toThrow(
      "STALE_CONTEXT",
    );
    await expect(
      db.query(
        `update private.advice_jobs set window_start=(
      select window_start from private.advice_jobs where id=$1) where id=$2`,
        [current.id, legacy],
      ),
    ).rejects.toMatchObject({ code: "23505" });
    await expect(
      db.query("update private.advice_jobs set window_end=null where id=$1", [
        current.id,
      ]),
    ).rejects.toMatchObject({ code: "23514" });
    expect(await value(context, params)).toEqual(original);
    expect(
      await value("select public.check_advice_dispatch($1,$2) v", params),
    ).toBe(true);
    expect(
      await value(
        "select public.publish_evolved_relationship_advice($1,$2,'give_space','title','body','{}') v",
        params,
      ),
    ).toBe(true);
    expect(await value("select public.claim_advice_job() v")).toBeNull();
  } finally {
    await db.close();
  }
}, 30000);
