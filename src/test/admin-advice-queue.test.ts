import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, beforeEach, expect, it } from "vitest";

const A = "43000000-0000-0000-0000-000000000001";
const B = "43000000-0000-0000-0000-000000000002";
const C = "43000000-0000-0000-0000-000000000003";
const S1 = "43000000-0000-0000-0000-000000000011";
const S2 = "43000000-0000-0000-0000-000000000012";
const SOLO = "43000000-0000-0000-0000-000000000013";

function extractAdviceQueueSql(): string {
  const source = readFileSync("agent-server/app/admin.py", "utf8");
  const match = source.match(/_ADVICE_SOURCE_QUEUE_SQL\s*=\s*"""([\s\S]*?)"""/);
  if (!match) throw new Error("_ADVICE_SOURCE_QUEUE_SQL not found in admin.py");
  return match[1];
}

type QueueRow = {
  ready_count: string | number;
  ready_batches: string | number;
  ready_oldest: Date | string | null;
  waiting_threshold_count: string | number;
  waiting_threshold_oldest: Date | string | null;
};

let db: PGlite;
const SQL = extractAdviceQueueSql();

async function queryQueue() {
  const row = (await db.query<QueueRow>(SQL)).rows[0];
  return {
    readyCount: Number(row.ready_count),
    readyBatches: Number(row.ready_batches),
    readyOldest: row.ready_oldest,
    waitingThresholdCount: Number(row.waiting_threshold_count),
    waitingThresholdOldest: row.waiting_threshold_oldest,
  };
}

async function seedNote(
  owner: string,
  space: string,
  noteAgeSql: string,
  eventAgeSql: string = noteAgeSql,
) {
  const { rows } = await db.query<{ id: string; revision: number }>(
    `insert into public.private_notes(owner_id, relationship_id, content, created_at)
     values ($1, $2, 'synthetic note', now() - $3::interval)
     returning id, revision`,
    [owner, space, noteAgeSql],
  );
  const note = rows[0];
  await db.query(
    `insert into private.advice_source_events(relationship_id, owner_id, source_id, revision, event_type, created_at, retry_at)
     values ($1, $2, $3, $4, 'upsert', now() - $5::interval, now() - $5::interval)
     on conflict (source_id, revision) do update
       set processed_at = null,
           created_at = excluded.created_at,
           retry_at = excluded.retry_at`,
    [space, owner, note.id, note.revision, eventAgeSql],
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
    insert into auth.users(id) values ('${A}'), ('${B}'), ('${C}');
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.exec(`
    insert into public.relationships(id, created_by, name, type) values
      ('${S1}', '${A}', 'space-1', 'friend'),
      ('${S2}', '${A}', 'space-2', 'friend'),
      ('${SOLO}', '${C}', 'solo-space', 'friend');
    insert into public.relationship_members(relationship_id, user_id) values
      ('${S1}', '${A}'), ('${S1}', '${B}'),
      ('${S2}', '${A}'), ('${S2}', '${C}'),
      ('${SOLO}', '${C}');
  `);
}, 40000);

beforeEach(async () => {
  await db.exec(`
    delete from private.advice_source_events;
    delete from private.advice_jobs;
    delete from private.advice_deliveries;
    delete from private.advice_recipient_state;
    delete from public.relationship_advice;
    delete from public.relationship_advice_settings;
    delete from public.private_notes;
    update private.advice_runtime
       set introduced_at = now() - interval '10 days',
           window_hour = 20,
           window_minutes = 60,
           min_interval_hours = 48;
    update private.membership_epochs set changed_at = now() - interval '10 days';
    update private.advice_setting_epochs set changed_at = now() - interval '10 days';
  `);
});

afterAll(async () => {
  await db?.close();
});

it("classifies fewer than 3 notes or single-day notes as waiting_threshold, never ready backlog", async () => {
  await seedNote(A, S1, "3 days");
  await seedNote(A, S1, "2 days");
  const twoNotes = await queryQueue();
  expect(twoNotes.readyCount).toBe(0);
  expect(twoNotes.readyBatches).toBe(0);
  expect(twoNotes.readyOldest).toBeNull();
  expect(twoNotes.waitingThresholdCount).toBe(2);
  expect(twoNotes.waitingThresholdOldest).not.toBeNull();

  // 3 notes all within the exact same Beijing day still do not meet the >=2 distinct days gate.
  await db.exec(`delete from private.advice_source_events; delete from public.private_notes;`);
  for (const offsetMinutes of [10, 20, 30]) {
    const { rows } = await db.query<{ id: string; revision: number }>(
      `insert into public.private_notes(owner_id, relationship_id, content, created_at)
       values ($1, $2, 'same day',
         (((now() - interval '2 days') at time zone 'Asia/Shanghai')::date::timestamp
          + make_interval(hours => 10, mins => $3)) at time zone 'Asia/Shanghai')
       returning id, revision`,
      [A, S1, offsetMinutes],
    );
    await db.query(
      `insert into private.advice_source_events(relationship_id, owner_id, source_id, revision, event_type, created_at, retry_at)
       values ($1, $2, $3, $4, 'upsert', now() - interval '2 days', now() - interval '1 minute')
       on conflict (source_id, revision) do update set processed_at = null`,
      [S1, A, rows[0].id, rows[0].revision],
    );
  }
  const sameDay = await queryQueue();
  expect(sameDay.readyCount).toBe(0);
  expect(sameDay.readyBatches).toBe(0);
  expect(sameDay.waitingThresholdCount).toBe(3);
});

it("classifies >=3 multi-day notes as ready backlog once a send window has opened, and isolates gate-waiting spaces", async () => {
  // Space 1: 3 notes across 2 days, all older than 2 days -> already missed at least one 20:00 CST window.
  await seedNote(A, S1, "4 days");
  await seedNote(A, S1, "3 days");
  await seedNote(A, S1, "2 days");
  // Space 2: only 2 notes across 2 days -> still waiting on trigger threshold.
  await seedNote(A, S2, "3 days");
  await seedNote(A, S2, "2 days");
  // Solo space: 3 notes across 2 days, but single-member space is ineligible.
  await seedNote(C, SOLO, "4 days");
  await seedNote(C, SOLO, "3 days");
  await seedNote(C, SOLO, "2 days");

  const mixed = await queryQueue();
  expect(mixed.readyCount).toBe(3);
  expect(mixed.readyBatches).toBe(1);
  expect(mixed.readyOldest).not.toBeNull();
  expect(mixed.waitingThresholdCount).toBe(5);
  expect(mixed.waitingThresholdOldest).not.toBeNull();

  // Disabling advice setting moves Space 1 out of ready backlog into waiting_threshold.
  await db.query(
    `insert into public.relationship_advice_settings(owner_id, relationship_id, enabled)
     values ($1, $2, false)`,
    [A, S1],
  );
  const disabled = await queryQueue();
  expect(disabled.readyCount).toBe(0);
  expect(disabled.readyBatches).toBe(0);
  expect(disabled.waitingThresholdCount).toBe(8);

  // Re-enabling, then adding recipient pause also suppresses ready backlog.
  await db.query(
    `update public.relationship_advice_settings set enabled = true where owner_id = $1 and relationship_id = $2`,
    [A, S1],
  );
  await db.query(
    `insert into private.advice_recipient_state(user_id, relationship_id, pause_until)
     values ($1, $2, now() + interval '3 days')`,
    [B, S1],
  );
  const paused = await queryQueue();
  expect(paused.readyCount).toBe(0);
  expect(paused.waitingThresholdCount).toBe(8);

  // Clearing pause and simulating a recent advice delivery (within 48h cooldown) keeps it out of ready backlog.
  await db.exec(`delete from private.advice_recipient_state;`);
  await db.query(
    `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
     values ($1, $2, $3, 'recent', 'recent', now() - interval '6 hours')`,
    [S1, A, B],
  );
  const cooledDown = await queryQueue();
  expect(cooledDown.readyCount).toBe(0);
  expect(cooledDown.waitingThresholdCount).toBe(8);
});

it("keeps newly-qualified batches out of ready backlog until their first daily send window starts", async () => {
  // Set the daily send window to 1 hour in the future (Beijing hour) so a 3rd note written right now
  // cannot legally be claimed until that upcoming window.
  await db.exec(`
    update private.advice_runtime
       set window_hour = (extract(hour from (now() at time zone 'Asia/Shanghai'))::int + 2) % 24,
           window_minutes = 60;
  `);
  // Two older notes + 3rd note written 1 minute ago: threshold met just now, before upcoming window.
  await seedNote(A, S1, "3 days");
  await seedNote(A, S1, "2 days");
  await seedNote(A, S1, "1 minute");

  const beforeWindow = await queryQueue();
  expect(beforeWindow.readyCount).toBe(0);
  expect(beforeWindow.readyBatches).toBe(0);
  expect(beforeWindow.waitingThresholdCount).toBe(3);
});

// Freeze Beijing time before tonight's window, regardless of the CI host timezone.
const today = "((now() at time zone 'Asia/Shanghai')::date::timestamp at time zone 'Asia/Shanghai')";
const evening = SQL.replace("now() AS now_ts", `${today} + interval '18 hours' AS now_ts`);

async function backlog(size = 3) {
  for (let i = 0; i < size; i++) await seedNote(A, S1, i ? "3 days" : "4 days");
  await db.exec("update private.advice_source_events set retry_at = created_at");
}

it("does not age a retried batch from before its backoff expired", async () => {
  await backlog();
  await db.exec(`update private.advice_source_events set attempts=1, retry_at=${today}+interval '10 hours'`);
  const [row] = (await db.query<QueueRow>(evening)).rows;
  expect(Number(row.ready_batches)).toBe(0);
  expect(Number(row.waiting_threshold_count)).toBe(3);
});

it("does not reuse a previous window already taken by a completed batch", async () => {
  await backlog();
  await db.query(`insert into private.advice_jobs(
    owner_id,relationship_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,
    sources,event_ids,status,window_start,window_end,recipient_epoch,policy_version,runtime_snapshot,policy_hash)
    values($1,$2,$3,0,0,0,0,'[]','{}','done',${today}-interval '4 hours',${today}-interval '3 hours',
           0,'fixture','{}','fixture')`, [A, S1, B]);
  const [row] = (await db.query<QueueRow>(evening)).rows;
  expect(Number(row.ready_batches)).toBe(0);
  await db.exec("update private.advice_jobs set status='failed'");
  expect(Number((await db.query<QueueRow>(evening)).rows[0].ready_batches)).toBe(1);
});

it("counts only the ten events a worker can claim in a single window", async () => {
  await backlog(12);
  const [row] = (await db.query<QueueRow>(evening)).rows;
  expect(Number(row.ready_batches)).toBe(1);
  expect(Number(row.ready_count)).toBe(10);
  expect(Number(row.waiting_threshold_count)).toBe(2);
});
