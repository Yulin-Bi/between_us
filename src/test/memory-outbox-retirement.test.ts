import { seedMemoryConsent } from "./consent-fixtures";
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

let db: PGlite;
const owner = "91000000-0000-4000-8000-000000000001";
const peer = "91000000-0000-4000-8000-000000000002";
const rid = "91000000-0000-4000-8000-000000000010";

async function root() {
  await db.exec("reset role");
}

async function as(uid: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub', $1, false)", [uid]);
}

async function value<T = unknown>(sql: string, params: unknown[] = []): Promise<T> {
  await root();
  return (await db.query<{ v: T }>(sql, params)).rows[0].v;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await root();
  await db.query("insert into auth.users(id) values($1),($2)", [owner, peer]);
  await db.query(
    "insert into public.relationships(id, created_by, name, type) values($1, $2, 'pair', 'couple')",
    [rid, owner],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id, user_id) values($1, $2), ($1, $3)",
    [rid, owner, peer],
  );
}, 30000);

afterAll(async () => {
  await db?.close();
});

it("078 stops enqueueing personal/shared_pattern outbox events while preserving shared_fact extraction and purge", async () => {
  // Enable personal source_memory and shared space_memory for both members.
  await as(owner);
  await seedMemoryConsent(db, "select public.set_memory_consent('source_memory', true, null, $1, '2000-01-01')",
    [["personal_items", "private_notes"]],
  );
  await seedMemoryConsent(db, "select public.set_memory_consent('space_memory', true, $1, $2, '2000-01-01')",
    [rid, ["relationship_wish_cards", "lightweight_agreements"]],
  );
  await as(peer);
  await seedMemoryConsent(db, "select public.set_memory_consent('space_memory', true, $1, $2, '2000-01-01')",
    [rid, ["relationship_wish_cards", "lightweight_agreements"]],
  );

  // Personal memo & private note should NOT enqueue legacy outbox rows.
  await root();
  await db.query(
    "insert into public.personal_items(owner_id, kind, content) values($1, 'memo', 'weekly reflection note')",
    [owner],
  );
  await db.query(
    "insert into public.private_notes(owner_id, relationship_id, content) values($1, $2, 'calm mood entry')",
    [owner, rid],
  );
  expect(
    await value<number>(
      "select count(*)::int v from private.memory_outbox where event_type='upsert' and coalesce(authorization_snapshot->>'scope_type','') <> 'shared'",
    ),
  ).toBe(0);

  // Shared deterministic fact (wish card) STILL enqueues shared+extract and finishes cleanly
  // without enqueueing an orphaned shared_pattern follow-up row.
  const cardId = await value<string>(
    "insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, status) values($1, $2, $3, $4, 'weekend coffee together', 'sent') returning id v",
    [crypto.randomUUID(), rid, owner, peer],
  );
  const job = await value<{ id: string; token: string } | null>(
    "select public.claim_extraction_job() v",
  );
  expect(job).not.toBeNull();
  const ctx = await value<{ scope: string; job_kind: string; root_id: string }>(
    "select public.extraction_job_context($1, $2) v",
    [job!.id, job!.token],
  );
  expect(ctx).toMatchObject({ scope: "shared", job_kind: "extract", root_id: cardId });

  const memId = await value<string>(
    "select public.finish_extraction_job($1, $2, $3) v",
    [
      job!.id,
      job!.token,
      {
        operation: "ADD",
        type: "shared_fact",
        concise_content: "weekend coffee together",
        factual_basis: [{ source_id: cardId, quote: "weekend coffee together" }],
        context_tag: "joint_fact",
        confidence: 1,
        potential_validity_days: 180,
      },
    ],
  );
  expect(memId).toBeTruthy();

  // Zero pending outbox rows (no orphaned shared_pattern!).
  expect(
    await value<number>(
      "select count(*)::int v from private.memory_outbox where status = 'pending'",
    ),
  ).toBe(0);
  expect(
    await value<number>(
      "select count(*)::int v from private.memory_outbox where p3_kind = 'shared_pattern'",
    ),
  ).toBe(0);

  // Invalidation still enqueues purge and purge_memory_batch drains it.
  await root();
  await db.query("select private.invalidate_memory($1)", [memId]);
  expect(
    await value<number>(
      "select count(*)::int v from private.memory_outbox where event_type = 'purge' and status = 'pending'",
    ),
  ).toBe(1);
  expect(await value<number>("select public.purge_memory_batch(10) v")).toBe(1);
  expect(
    await value<number>(
      "select count(*)::int v from private.memory_outbox where status = 'pending'",
    ),
  ).toBe(0);
});
