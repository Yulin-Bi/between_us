import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { expect, it } from "vitest";

type Claim = { id: string; token: string };

it("upgrades live extraction leases and both dependency kinds without losing revocation", async () => {
  const db = new PGlite();
  const owner = crypto.randomUUID(),
    peer = crypto.randomUUID(),
    rid = crypto.randomUUID();
  const files = readdirSync("supabase/migrations").sort();
  const apply = (f: string) =>
    db.exec(readFileSync("supabase/migrations/" + f, "utf8"));
  const value = async <T = unknown>(expr: string, args: unknown[] = []) =>
    (await db.query<{ v: T }>("select (select " + expr + ") as v", args))
      .rows[0].v;
  const claim = () => value<Claim>("public.claim_extraction_job()");
  const read = (j: Claim) =>
    value("public.extraction_job_context($1,$2)", [j.id, j.token]);
  const finish = (j: Claim, id: string, content: string) =>
    value<string>("public.finish_extraction_job($1,$2,$3)", [
      j.id,
      j.token,
      {
        type: "shared_fact",
        concise_content: content,
        factual_basis: [{ source_id: id, quote: content }],
      },
    ]);
  async function card(content: string) {
    const id = crypto.randomUUID();
    await db.query(
      "insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values ($1,$2,$3,$4,$5)",
      [id, rid, owner, peer, content],
    );
    const job = await claim();
    expect(job).toBeTruthy();
    return { id, job };
  }
  try {
    await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;
      create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
      create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
      grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
    const cut = files.findIndex((f) => f.includes("0118_"));
    expect(cut).toBeGreaterThan(0);
    for (const f of files.slice(0, cut)) await apply(f);
    await db.exec(`insert into auth.users(id) values('${owner}'),('${peer}');
      insert into public.relationships(id,created_by,name,type) values('${rid}','${owner}','test','friend');
      insert into public.relationship_members(relationship_id,user_id) values('${rid}','${owner}'),('${rid}','${peer}');`);
    const grant = async (id: string, enabled: boolean) => {
      await value("set_config('request.jwt.claim.sub',$1,false)", [id]);
      await value(
        "public.set_memory_consent('space_memory',$1,$2,array['relationship_wish_cards'],'2000-01-01')",
        [enabled, rid],
      );
    };
    await grant(owner, true);
    await grant(peer, true);

    async function existing(text: string) {
      const { id, job } = await card(text);
      await read(job);
      return finish(job, id, text);
    }
    const input = await existing("first"),
      derived = await existing("second");
    await db.query(
      "insert into private.memory_comparison_dependencies values ($1,$2,1)",
      [derived, input],
    );
    const pending = await card("across upgrade");
    const before = await read(pending.job);
    await db.query(
      "insert into private.extraction_usage(owner_id,calls) values ($1,1)",
      [owner],
    );
    await expect(apply(files[cut])).rejects.toThrow("LEGACY_BATCH_HAS_DATA");
    await db.exec("rollback");
    expect(await value("count(*)::int from private.extraction_usage")).toBe(1);
    await db.exec(
      "delete from private.extraction_usage; update private.extraction_snapshots set charged=true",
    );
    await expect(apply(files[cut])).rejects.toThrow(
      "NON_CANONICAL_EXTRACTION_SNAPSHOT",
    );
    await db.exec("rollback");
    expect(
      await value(
        "count(*)::int from private.extraction_snapshots where charged",
      ),
    ).toBe(3);
    await db.exec("update private.extraction_snapshots set charged=false");
    await db.exec(`insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status)
       select '${owner}','memo',1,now()-(n+1)*interval '1 day',now()-n*interval '1 day',s
       from (values(1,'skipped'),(2,'done'),(3,'pending')) a(n,s);
       insert into private.review_input_snapshots(job_id,token,sources,memberships,processing_epoch)
       select id,gen_random_uuid(),'[]','{}',0 from public.review_jobs;`);
    for (const f of files.slice(cut)) await apply(f);
    expect(
      await value("to_regclass('private.extraction_snapshots')"),
    ).toBeNull();
    expect(
      await value("to_regprocedure('public.claim_daily_memory_job()')"),
    ).toBeNull();
    expect(await value("count(*)::int from public.review_jobs")).toBe(3);
    expect(
      await value(
        "array_agg(status order by status) from public.review_jobs j join private.review_input_snapshots s on s.job_id=j.id",
      ),
    ).toEqual(["done", "pending"]);
    const proof = await value(
      "context_token from private.memory_outbox where id=$1",
      [pending.job.id],
    );
    expect(proof).toBe(pending.job.token);
    const committed = await finish(pending.job, pending.id, "across upgrade");
    expect(committed).toBeTruthy();
    expect(await finish(pending.job, pending.id, "across upgrade")).toBe(
      committed,
    );
    expect(before).toMatchObject({ scope: "shared", root_id: pending.id });
    expect(
      await value("private.memory_depends_on($1,$2)", [derived, input]),
    ).toBe(true);
    expect(
      await value(
        "count(*)::int from private.memory_dependencies where memory_id=$1",
        [derived],
      ),
    ).toBe(3);
    await db.query(
      "insert into private.memory_comparison_dependencies values ($1,$2,1) on conflict do nothing",
      [derived, input],
    );
    await expect(
      db.query(
        "insert into private.memory_comparison_dependencies values ($1,$1,1)",
        [input],
      ),
    ).rejects.toThrow("memory_dependency_not_self");
    await expect(
      db.query(
        "insert into private.memory_comparison_dependencies values ($1,gen_random_uuid(),1)",
        [input],
      ),
    ).rejects.toThrow(/foreign key/);
    await expect(
      db.query(
        "insert into private.memory_dependencies(memory_id,dependency_version) values($1,1)",
        [input],
      ),
    ).rejects.toThrow("memory_dependency_target");
    await db.query(
      "delete from private.memory_comparison_dependencies where memory_id=$1",
      [derived],
    );
    expect(
      await value(
        "count(*)::int from private.memory_dependencies where memory_id=$1 and consent_id is not null",
        [derived],
      ),
    ).toBe(2);
    await db.exec("set role authenticated");
    await expect(
      db.query("select * from private.memory_comparison_dependencies"),
    ).rejects.toThrow(/permission denied/);
    await expect(
      db.query("select * from private.memory_dependencies"),
    ).rejects.toThrow(/permission denied/);
    await db.exec("reset role");

    const { job, id } = await card("retry");
    await expect(finish(job, id, "retry")).rejects.toThrow("STALE_CONTEXT");
    expect(await read(job)).toEqual(await read(job));
    await value("public.fail_extraction_job($1,$2,'retry')", [
      job.id,
      job.token,
    ]);
    await db.query(
      "update private.memory_outbox set retry_at=now() where id=$1",
      [job.id],
    );
    const retry = await claim();
    expect(retry.token).not.toBe(job.token);
    await expect(finish(job, id, "retry")).rejects.toThrow("FORBIDDEN");
    await expect(finish(retry, id, "retry")).rejects.toThrow("STALE_CONTEXT");
    await read(retry);
    await grant(peer, false);
    await expect(finish(retry, id, "retry")).rejects.toThrow(
      /STALE_CONTEXT|FORBIDDEN/,
    );
    expect(await value("private.memory_unit_valid($1)", [committed])).toBe(
      false,
    );
    await db.exec("select public.set_review_runtime_ready(true)");
    const first = await value("ctid::text from public.review_runtime");
    await db.exec("select public.set_review_runtime_ready(true)");
    expect(await value("ctid::text from public.review_runtime")).toBe(first);
    await db.exec("select public.set_review_runtime_ready(false)");
    expect(await value("ready from public.review_runtime")).toBe(false);
    await db.exec(
      "select public.maintain_memory_batch();select public.purge_memory_batch(10)",
    );
  } finally {
    await db.close();
  }
}, 60000);
