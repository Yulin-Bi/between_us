import { changeAdvice } from "./consent-fixtures";
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";
import type { PersonalMemory } from "../lib/memory/types";
let db: PGlite;
async function root() {
  await db.exec("reset role");
}
async function as(uid: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [uid]);
}
async function value<T>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}
async function user() {
  await root();
  const id = crypto.randomUUID();
  await db.query("insert into auth.users(id) values($1)", [id]);
  await as(id);
  return id;
}
async function state() {
  return value<PersonalMemory>("select public.get_personal_memory() v");
}
async function save(answers: object, enabled = true, version?: number) {
  await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,$2,true) v",
    [answers, version ?? (await state()).version],
  );
  await value("select public.set_personal_preference_analysis($1) v", [enabled]);
  return state();
}
async function recall(
  uid: string,
  space: string | null = null,
  scene = "personal_chat",
) {
  await root();
  return value<{ id: string; content: string }[]>(
    "select (private.capture_personal_memory($1,$2,$3,now()+interval '1 hour')->'memories') v",
    [uid, space, scene],
  );
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;
    insert into auth.users(id) values('10000000-0000-0000-0000-000000000001');`);
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("incremental answers keep onboarding open until completion and remain separate from analysis consent", async () => {
  await user();
  const initial = await state();
  const toggled = await value<PersonalMemory>(
    "select public.set_personal_preference_analysis(true) v",
  );
  expect(toggled).toMatchObject({
    version: initial.version,
    onboarding_status: "pending",
    analysis_enabled: true,
    entries: [],
  });
  const step = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,$2,false) v",
    [{ care: "synthetic card one" }, initial.version],
  );
  expect(step.onboarding_status).toBe("pending");
  expect(step.entries[0].value).toBe("synthetic card one");
  const off = await value<PersonalMemory>(
    "select public.set_personal_preference_analysis(false) v",
  );
  expect(off.version).toBe(step.version);
  expect(off.entries).toEqual(step.entries);
  expect(off.onboarding_status).toBe("pending");
  const done = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,$2,true) v",
    [
      { care: "synthetic card one", focus: "synthetic last card" },
      step.version,
    ],
  );
  expect(done.onboarding_status).toBe("completed");
  expect(done.analysis_enabled).toBe(false);
  expect(done.memories).toEqual([]);
});
it("independent consent updates neither overwrite answers nor make stale drafts current", async () => {
  await user();
  const first = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,0,true) v",
    [{ care: "old" }],
  );
  const latest = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,$2,true) v",
    [{ care: "other device" }, first.version],
  );
  await value("select public.set_personal_preference_analysis(true) v");
  await expect(
    value("select public.save_personal_preference_answers($1,$2,true) v", [
      { care: "stale draft" },
      first.version,
    ]),
  ).rejects.toThrow("PREFERENCES_CONFLICT");
  expect((await state()).entries[0].value).toBe("other device");
  expect((await state()).version).toBe(latest.version);
});
it("answer saving cannot re-enable an independently revoked analysis setting", async () => {
  await user();
  await value("select public.set_personal_preference_analysis(true) v");
  const first = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,0,true) v",
    [{ care: "confirmed" }],
  );
  await value("select public.set_personal_preference_analysis(false) v");
  const second = await value<PersonalMemory>(
    "select public.save_personal_preference_answers($1,$2,true) v",
    [{ care: "edited after opt out" }, first.version],
  );
  expect(second.analysis_enabled).toBe(false);
  expect(second.memories).toEqual([]);
});
it("independent controls reject anonymous/service writes and pause during account deletion", async () => {
  const uid = await user();
  await root();
  await db.exec("set role anon");
  await expect(
    db.query("select public.set_personal_preference_analysis(true)"),
  ).rejects.toThrow();
  await expect(
    db.query("select public.save_personal_preference_answers('{}',0)"),
  ).rejects.toThrow();
  await root();
  await db.exec("set role service_role");
  await expect(
    db.query("select public.set_personal_preference_analysis(true)"),
  ).rejects.toThrow();
  await as(uid);
  await db.exec("select public.request_account_deletion()");
  await expect(
    db.query("select public.set_personal_preference_analysis(true)"),
  ).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query("select public.save_personal_preference_answers('{}',0)"),
  ).rejects.toThrow("FORBIDDEN");
});

it("only new registrations receive onboarding; skipping preserves the default analysis setting", async () => {
  await as("10000000-0000-0000-0000-000000000001");
  expect((await state()).onboarding_status).toBe("existing");
  await user();
  expect((await state()).onboarding_status).toBe("pending");
  await db.exec("select public.skip_preference_onboarding()");
  expect(await state()).toMatchObject({
    onboarding_status: "skipped",
    analysis_enabled: true,
    memories: [],
  });
});
it("answers save with analysis off; one global opt-in maps confirmed entries without a model or outbox extraction", async () => {
  const uid = await user();
  const a = await save(
    { care: "synthetic care", focus: "synthetic goal" },
    false,
  );
  expect(a.entries).toHaveLength(2);
  expect(a.memories).toEqual([]);
  expect(await recall(uid)).toEqual([]);
  await as(uid);
  const b = await save({ care: "synthetic care", focus: "synthetic goal" });
  expect(b.memories).toHaveLength(2);
  expect(
    b.memories.every(
      (m) =>
        m.source_kind === "user_confirmed" &&
        m.confirmation_state === "confirmed",
    ),
  ).toBe(true);
  expect(await recall(uid)).toHaveLength(2);
  expect(
    await value(
      "select count(*)::int v from private.memory_outbox where event_type='upsert' and source_table='profile_entries'",
    ),
  ).toBe(0);
});
it("A/B and service role cannot read each other's private answers or bypass the management RPC", async () => {
  const saved = await save({ tone: "synthetic private preference" });
  const startup = await value("select public.personal_memory_state() v");
  expect(startup).toMatchObject({ entries: [], analysis_enabled: true });
  expect(startup).not.toHaveProperty("memories");
  expect(await value("select public.personal_memory_state(true,false)->'entries' v")).toEqual(saved.entries);
  const b = await user();
  expect((await state()).entries).toEqual([]);
  await expect(
    db.query("select * from private.profile_entries"),
  ).rejects.toThrow();
  await expect(
    db.query("select public.manage_memory($1,'forget')", [
      saved.memories[0].id,
    ]),
  ).rejects.toThrow();
  await root();
  await db.exec("set role service_role");
  await expect(
    db.query("select * from private.profile_entries"),
  ).rejects.toThrow();
  await as(b);
  await save({ tone: "synthetic B" });
  expect((await state()).entries[0].value).toBe("synthetic B");
});
it("edits invalidate old memory and descendants; unchanged saves do not duplicate or revoke memories", async () => {
  const uid = await user();
  const first = await save({ care: "version one" });
  const mid = first.memories[0].id;
  const same = await save({ care: "version one" });
  expect(same.memories.map((m) => m.id)).toEqual([mid]);
  await root();
  const artifact = crypto.randomUUID();
  await db.query(
    "insert into private.context_artifacts(artifact_kind,artifact_id,owner_id) values('cache',$1,$2)",
    [artifact, uid],
  );
  await db.query(
    "insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id) values('cache',$1,'memory','memory_units',$2)",
    [artifact, mid],
  );
  await as(uid);
  const edited = await save({ care: "version two" });
  expect(edited.entries[0].version).toBe(2);
  expect(edited.memories).toHaveLength(1);
  expect(edited.memories[0].content).toContain("version two");
  await root();
  expect(
    await value(
      "select context_allowed v from private.context_artifacts where artifact_id=$1",
      [artifact],
    ),
  ).toBe(false);
  expect((await recall(uid)).some((m) => m.id === mid)).toBe(false);
});
it("one global preference grant keeps confirmed preferences visible while the old advice off switch gates the pipeline", async () => {
  const a = await user();
  await save({ conflict: "synthetic confirmed preference" });
  expect(await recall(a)).toHaveLength(1);
  const space = await value<{ id: string }>(
    'select public.relationship_action(\'create\',\'{"name":"synthetic","type":"friend"}\') v',
  );
  const b = await user();
  await root();
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [space.id, b],
  );
  // 场景门禁（建议管线、协商信号）由 cross-user-advice / memory-extraction 套件验证。
  expect(
    await value("select private.advice_subject_allowed($1,$2) v", [a, space.id]),
  ).toBe(true);
  await as(a);
  await changeAdvice(db, space.id, false);
  await root();
  expect(
    await value("select private.advice_subject_allowed($1,$2) v", [a, space.id]),
  ).toBe(false);
  expect(await recall(a)).toHaveLength(1);
});
it("opt-out stops recall and clears derived bodies, but retains editable answers", async () => {
  const uid = await user();
  await save({ tone: "synthetic" });
  await save({ tone: "synthetic" }, false);
  expect((await state()).entries).toHaveLength(1);
  expect((await state()).memories).toEqual([]);
  expect(await recall(uid)).toEqual([]);
  await value("select public.purge_memory_batch() v");
  expect(
    await value(
      "select count(*)::int v from private.memory_units where owner_id=$1",
      [uid],
    ),
  ).toBe(0);
});
it("forget suppression survives edits and grant cycles, until explicit owner restore", async () => {
  const uid = await user();
  const first = await save({ care: "synthetic" });
  await db.query("select public.manage_memory($1,'forget')", [
    first.memories[0].id,
  ]);
  await save({ care: "changed" });
  await save({ care: "changed" }, false);
  await save({ care: "changed" });
  expect((await state()).entries[0].suppressed).toBe(true);
  expect(await recall(uid)).toEqual([]);
  await as(uid);
  await db.query("select public.restore_memory_source('profile_entries',$1)", [
    first.entries[0].id,
  ]);
  expect(await recall(uid)).toHaveLength(1);
});
it("archive stops recall without deleting the answer; clearing answers tombstones sources", async () => {
  const uid = await user();
  const first = await save({ care: "synthetic" });
  await db.query("select public.manage_memory($1,'archive')", [
    first.memories[0].id,
  ]);
  expect(await recall(uid)).toEqual([]);
  await as(uid);
  await save({ care: "synthetic" });
  expect(await recall(uid)).toEqual([]);
  await as(uid);
  const cleared = await save({});
  expect(cleared.entries).toEqual([]);
  expect(cleared.memories).toEqual([]);
  await root();
  expect(
    await value(
      "select deleted v from private.source_revisions where source_table='profile_entries' and source_id=$1",
      [first.entries[0].id],
    ),
  ).toBe(true);
});
it("stale devices cannot overwrite the latest preference or consent version", async () => {
  await user();
  const first = await save({ care: "first" });
  await save({ care: "latest" });
  await expect(save({ care: "stale" }, false, first.version)).rejects.toThrow(
    "PREFERENCES_CONFLICT",
  );
  expect((await state()).entries[0].value).toBe("latest");
  expect((await state()).analysis_enabled).toBe(true);
});
it("invalid fields and oversized answers fail atomically", async () => {
  await user();
  await expect(save({ unexpected: "value" })).rejects.toThrow(
    "INVALID_PREFERENCES",
  );
  await expect(save({ care: "x".repeat(201) })).rejects.toThrow(
    "INVALID_PREFERENCES",
  );
  await expect(save({ care: { bad: "type" } })).rejects.toThrow(
    "INVALID_PREFERENCES",
  );
  expect((await state()).entries).toEqual([]);
  expect((await state()).analysis_enabled).toBe(true);
});
it("grace period pauses confirmed memory reversibly; private erasure clears answers and does not prompt again", async () => {
  const uid = await user();
  await save({ care: "synthetic grace" });
  await db.exec("select public.request_account_deletion()");
  expect((await state()).paused).toBe(true);
  await expect(save({ care: "blocked" })).rejects.toThrow("FORBIDDEN");
  await expect(recall(uid)).rejects.toThrow("FORBIDDEN");
  await as(uid);
  await db.exec("select public.withdraw_account_deletion()");
  expect(await recall(uid)).toHaveLength(1);
  await as(uid);
  await db.exec("select private.erase_private_data()");
  expect(await state()).toMatchObject({
    entries: [],
    memories: [],
    analysis_enabled: false,
    onboarding_status: "skipped",
  });
});
it("final account deletion clears answers, settings, source-derived bodies and private history", async () => {
  const uid = await user();
  await save({ care: "synthetic deletion" });
  await db.exec("select public.request_account_deletion()");
  await root();
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 day' where user_id=$1",
    [uid],
  );
  await db.query("select public.execute_account_deletion($1)", [uid]);
  expect(
    await value(
      "select count(*)::int v from private.profile_entries where owner_id=$1",
      [uid],
    ),
  ).toBe(0);
  expect(
    await value(
      "select count(*)::int v from private.preference_state where owner_id=$1",
      [uid],
    ),
  ).toBe(0);
  expect(
    await value(
      "select count(*)::int v from private.memory_units where owner_id=$1",
      [uid],
    ),
  ).toBe(0);
});
