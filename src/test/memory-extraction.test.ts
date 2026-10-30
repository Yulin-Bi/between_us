import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";
let db: PGlite,
  owner: string,
  peer: string,
  third: string,
  rid: string,
  other: string;
type Job = { id: string; token: string };
type RecordInput = {
  source_id: string;
  source_table: string;
  content: string;
  at: string;
};
type Context = {
  root_id: string;
  scope: string;
  job_kind: string;
  records: RecordInput[];
};
const uuid = () => crypto.randomUUID();
async function root() {
  await db.exec("reset role");
}
async function as(id = owner) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id]);
}
async function v<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}
async function fixture() {
  await root();
  await db.exec(
    "update private.memory_outbox set status='cancelled' where status in ('pending','running')",
  );
  await db.exec("delete from private.extraction_usage");
  owner = uuid();
  peer = uuid();
  third = uuid();
  rid = uuid();
  other = uuid();
  await db.query("insert into auth.users(id) values($1),($2),($3)", [
    owner,
    peer,
    third,
  ]);
  for (const space of [rid, other])
    await db.query(
      "insert into public.relationships(id,created_by,name,type) values($1,$2,'synthetic','friend')",
      [space, owner],
    );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2),($1,$3),($4,$2),($4,$5)",
    [rid, owner, peer, other, third],
  );
}
async function grant(
  sources = ["personal_items"],
  id = owner,
  purpose = "source_memory",
  space: string | null = null,
) {
  await as(id);
  return v("select public.set_memory_consent($1,true,$2,$3,'2000-01-01') v", [
    purpose,
    space,
    sources,
  ]);
}
async function memo(content = "synthetic goal evidence") {
  await root();
  return v<string>(
    "insert into public.personal_items(owner_id,kind,content) values($1,'memo',$2) returning id v",
    [owner, content],
  );
}
async function note(
  content = "synthetic emotion evidence",
  day = "2026-10-20",
  space = rid,
) {
  await root();
  return v<string>(
    "insert into public.private_notes(owner_id,relationship_id,content,created_at) values($1,$2,$3,$4) returning id v",
    [owner, space, content, day + "T12:00:00Z"],
  );
}
async function card(
  content = "synthetic shared card",
  day = "2026-10-20",
  status = "sent",
) {
  await root();
  return v<string>(
    "insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,created_at) values($1,$2,$3,$4,$5,$6,$7) returning id v",
    [uuid(), rid, owner, peer, content, status, day + "T12:00:00Z"],
  );
}
async function claim() {
  await root();
  return v<Job | null>("select public.claim_extraction_job() v");
}
async function context(j: Job) {
  await root();
  return v<Context>("select public.extraction_job_context($1,$2) v", [
    j.id,
    j.token,
  ]);
}
function plan(c: Context, body = "synthetic goal", type = "goal") {
  return {
    operation: "ADD",
    type,
    concise_content: body,
    context_tag:
      type === "pattern"
        ? "emotion_pattern"
        : type === "shared_fact"
          ? "joint_fact"
          : type === "preference"
            ? "care"
            : "goal",
    confidence: 0.7,
    potential_validity_days: 30,
    factual_basis: c.records
      .filter((r) => type !== "shared_fact" || r.source_id === c.root_id)
      .map((r) => ({
        source_id: r.source_id,
        quote: r.content.slice(0, 80),
      })),
  };
}
async function finish(j: Job, p: object) {
  await root();
  return v<string>("select public.finish_extraction_job($1,$2,$3) v", [
    j.id,
    j.token,
    p,
  ]);
}
async function capture(scene = "memo_review", space: string | null = null) {
  await root();
  return v<{ memories: { id: string; field: string; content: string }[] }>(
    "select private.capture_personal_memory($1,$2,$3,now()+interval '1 minute') v",
    [owner, space, scene],
  );
}
async function sharedPattern(extraNeighbour = false) {
  await fixture();
  await grant(["relationship_wish_cards"], owner, "space_memory", rid);
  await grant(["relationship_wish_cards"], peer, "space_memory", rid);
  const sources = [
    await card("shared walk after dinner one", "2026-10-20"),
    await card("shared walk after dinner two", "2026-10-21"),
    await card("shared walk after dinner three", "2026-10-22"),
  ];
  const neighbour = extraNeighbour
    ? await card("unrelated shared neighbour", "2026-10-23")
    : null;
  for (let n = 0; n < 8; n++) {
    const j = (await claim())!;
    const c = await context(j);
    if (c.job_kind === "shared_pattern") {
      const p = plan(c, "We often choose a short walk together", "pattern");
      p.context_tag = "communication";
      p.factual_basis = p.factual_basis.filter((b) =>
        sources.includes(b.source_id),
      );
      return { id: await finish(j, p), sources, neighbour };
    }
    await finish(
      j,
      plan(
        c,
        c.records.find((r) => r.source_id === c.root_id)!.content,
        "shared_fact",
      ),
    );
  }
  throw Error("No shared pattern job queued");
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`,
  );
  for (const f of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + f, "utf8"));
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("an explicitly closed source grant cannot be bypassed by old profile grants", async () => {
  await fixture();
  await as();
  await v(
    "select public.set_memory_consent('source_memory',false,null,array['personal_items','private_notes']) v",
  );
  await grant(["personal_items"], owner, "profile_memory");
  await memo();
  expect(await claim()).toBeNull();
  await grant();
  expect(await claim()).not.toBeNull();
});
it("todo changes never consume model quota", async () => {
  await fixture();
  await grant();
  await root();
  await db.query(
    "insert into public.personal_items(owner_id,kind,content) values($1,'todo','synthetic todo')",
    [owner],
  );
  expect(await claim()).toBeNull();
  expect(
    await v(
      "select count(*)::int v from private.extraction_usage where owner_id=$1",
      [owner],
    ),
  ).toBe(0);
});
it("raw analysis does not enable or overwrite the manual preference control", async () => {
  await fixture();
  await as();
  await v("select public.set_personal_preference_analysis(false) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { care: "manual preference" },
  ]);
  await grant();
  await as();
  expect(
    await v("select public.get_personal_memory()->'analysis_enabled' v"),
  ).toBe(false);
});
it("inferences remain candidates until confirmation, then obey source deletion", async () => {
  await fixture();
  await grant();
  const source = await memo();
  const j = (await claim())!;
  const c = await context(j),
    mid = await finish(j, plan(c));
  expect((await capture()).memories).toEqual([]);
  await as();
  await v("select public.manage_memory($1,'confirm') v", [mid]);
  expect((await capture()).memories).toMatchObject([
    { id: mid, field: "inferred" },
  ]);
  await root();
  await db.query("delete from public.personal_items where id=$1", [source]);
  expect((await capture()).memories).toEqual([]);
});
it.each(["edit", "revoke", "grace", "lease"])(
  "%s blocks even a NO_OP acknowledgement from an old extraction context",
  async (action) => {
    await fixture();
    await grant();
    const source = await memo(),
      j = (await claim())!;
    await context(j);
    if (action === "edit") {
      await root();
      await db.query(
        "update public.personal_items set content='edited synthetic' where id=$1",
        [source],
      );
    }
    if (action === "revoke") {
      await as();
      await v(
        "select public.set_memory_consent('source_memory',false,null,array['personal_items']) v",
      );
    }
    if (action === "grace") {
      await as();
      await v("select public.request_account_deletion() v");
    }
    if (action === "lease") {
      await root();
      await db.query(
        "update private.memory_outbox set lease_until=now()-interval '1 second' where id=$1",
        [j.id],
      );
    }
    await expect(finish(j, { operation: "NO_OP" })).rejects.toThrow(
      /STALE_CONTEXT|FORBIDDEN/,
    );
  },
);
it("evidence must quote a real input; an unrelated source ID cannot be laundered", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!,
    c = await context(j);
  const p = plan(c);
  p.factual_basis = [{ source_id: uuid(), quote: "fabricated" }];
  await expect(finish(j, p)).rejects.toThrow("INVALID_EVIDENCE");
  p.factual_basis = [
    { source_id: c.records[0].source_id, quote: "not in any source" },
  ];
  await expect(finish(j, p)).rejects.toThrow("INVALID_EVIDENCE");
});
it("a repeated context call charges once; the fifth model context hits the per-owner ceiling", async () => {
  await fixture();
  await grant();
  for (let n = 0; n < 4; n++) {
    await memo("synthetic evidence " + n);
    const j = (await claim())!;
    await context(j);
    await context(j);
    await finish(j, { operation: "NO_OP" });
  }
  await memo("synthetic fifth");
  const j = (await claim())!;
  await expect(context(j)).rejects.toThrow("RATE_LIMITED");
  await root();
  expect(
    await v("select calls v from private.extraction_usage where owner_id=$1", [
      owner,
    ]),
  ).toBe(4);
});
it("site-wide extraction ceiling is atomic and separate from existing chat/review quotas", async () => {
  await fixture();
  await grant();
  await memo();
  await root();
  await db.query(
    "insert into private.extraction_usage(owner_id,calls) values($1,40)",
    [peer],
  );
  const j = (await claim())!;
  await expect(context(j)).rejects.toThrow("RATE_LIMITED");
  await root();
  await db.query("delete from private.extraction_usage where owner_id=$1", [
    peer,
  ]);
  expect(
    await v("select count(*)::int v from private.ai_usage where user_id=$1", [
      owner,
    ]),
  ).toBe(0);
});
it("an identical candidate merges exact-scope evidence; confirmed preferences cannot be overwritten", async () => {
  await fixture();
  await grant();
  await memo();
  let j = (await claim())!,
    c = await context(j);
  const mid = await finish(j, plan(c));
  await memo("synthetic second evidence");
  j = (await claim())!;
  c = await context(j);
  expect(await finish(j, plan(c))).toBe(mid);
  await root();
  expect(
    await v("select operation v from private.memory_units where id=$1", [mid]),
  ).toBe("MERGE");
  expect(
    await v(
      "select count(*)::int v from private.memory_sources where memory_id=$1",
      [mid],
    ),
  ).toBe(2);
  await as();
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { care: "explicit manual value" },
  ]);
  await memo("synthetic conflicting evidence");
  j = (await claim())!;
  c = await context(j);
  const conflict = await finish(
    j,
    plan(c, "different inferred preference", "preference"),
  );
  await root();
  expect(
    await v("select operation v from private.memory_units where id=$1", [
      conflict,
    ]),
  ).toBe("REVIEW_REQUIRED");
  await as();
  await v("select public.manage_memory($1,'confirm') v", [conflict]);
  expect(
    await v("select public.get_personal_memory()->'entries'->0->>'value' v"),
  ).toBe("explicit manual value");
});
it("a single emotion or three inputs with only one evidence quote cannot become a stable pattern", async () => {
  await fixture();
  await grant(["private_notes"]);
  await note();
  let j = (await claim())!,
    c = await context(j);
  await expect(finish(j, plan(c, "recent pattern", "pattern"))).rejects.toThrow(
    "INSUFFICIENT_EVIDENCE",
  );
  await root();
  await db.query(
    "update private.memory_outbox set status='cancelled' where id=$1",
    [j.id],
  );
  await note("synthetic second", "2026-10-21");
  await note("synthetic third", "2026-10-22");
  j = (await claim())!;
  c = await context(j);
  const p = plan(c, "recent pattern", "pattern");
  p.factual_basis = p.factual_basis.slice(0, 1);
  await expect(finish(j, p)).rejects.toThrow("INSUFFICIENT_EVIDENCE");
  const mid = await finish(j, plan(c, "recent pattern", "pattern"));
  await as();
  await v("select public.manage_memory($1,'confirm') v", [mid]);
  expect((await capture("personal_chat", rid)).memories).toMatchObject([
    { id: mid, field: "inferred" },
  ]);
  expect((await capture("personal_chat", other)).memories).toEqual([]);
});
it("forget survives raw edits and grant off/on; only explicit restoration permits extraction", async () => {
  await fixture();
  await grant();
  const source = await memo(),
    j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c));
  await as();
  await v("select public.manage_memory($1,'forget') v", [mid]);
  await root();
  await db.query(
    "update public.personal_items set content='edited synthetic' where id=$1",
    [source],
  );
  await grant();
  expect(await claim()).toBeNull();
  await as();
  await v("select public.restore_memory_source('personal_items',$1) v", [
    source,
  ]);
  expect(await claim()).not.toBeNull();
});
it("insufficient emotion history skips bodies and model quota before a checked NO_OP", async () => {
  await fixture();
  await grant(["private_notes"]);
  await note();
  const j = (await claim())!,
    c = await context(j);
  expect(c.records).toEqual([]);
  await root();
  expect(
    await v(
      "select count(*)::int v from private.extraction_usage where owner_id=$1",
      [owner],
    ),
  ).toBe(0);
  expect(await finish(j, { operation: "NO_OP" })).toBeNull();
});
it("a confirmed long-term inferred preference is not aged out merely for being old", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c, "long term preference", "preference"));
  await as();
  await v("select public.manage_memory($1,'confirm') v", [mid]);
  await root();
  await db.query(
    "update private.memory_units set updated_at=now()-interval '200 days' where id=$1",
    [mid],
  );
  await v("select public.maintain_memory_batch() v");
  expect(
    await v("select lifecycle_state v from private.memory_units where id=$1", [
      mid,
    ]),
  ).toBe("active");
  expect(
    await v("select valid_until v from private.memory_units where id=$1", [
      mid,
    ]),
  ).toBeNull();
});
it("corrections retain provenance and a stale edit cannot overwrite a newer confirmation", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c));
  await as();
  await v("select public.correct_memory($1,1,'user correction') v", [mid]);
  await expect(
    v("select public.correct_memory($1,1,'stale correction') v", [mid]),
  ).rejects.toThrow();
  expect((await capture()).memories[0].content).toBe("user correction");
});
it("a changed/deleted member source queues surviving evidence without copying the stale summary", async () => {
  await fixture();
  await grant();
  await memo("synthetic survivor");
  const deleted = await memo("synthetic deleted");
  const j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c));
  await root();
  await db.query("delete from public.personal_items where id=$1", [deleted]);
  expect(await v("select private.memory_unit_valid($1) v", [mid])).toBe(false);
  const next = (await claim())!;
  const fresh = await context(next);
  expect(JSON.stringify(fresh.records)).not.toContain("synthetic deleted");
  expect(fresh.records.length).toBeGreaterThan(0);
});
it("expiry archives inferred memory while leaving a confirmed questionnaire preference valid", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c));
  await root();
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 second' where id=$1",
    [mid],
  );
  await as();
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { care: "manual persistent" },
  ]);
  await root();
  await v("select public.maintain_memory_batch() v");
  expect(
    await v("select lifecycle_state v from private.memory_units where id=$1", [
      mid,
    ]),
  ).toBe("archived");
  expect(
    await v(
      "select count(*)::int v from private.memory_audit where memory_id=$1 and operation='archive'",
      [mid],
    ),
  ).toBe(1);
  expect((await capture()).memories.map((x) => x.field)).toEqual([]); // memo scene excludes care
});
it("shared card memory requires two current grants and never enters AC", async () => {
  await fixture();
  await grant(["relationship_wish_cards"], owner, "space_memory", rid);
  await card();
  expect(await claim()).toBeNull();
  await grant(["relationship_wish_cards"], peer, "space_memory", rid);
  const j = (await claim())!,
    c = await context(j);
  const mid = await finish(
    j,
    plan(
      c,
      c.records.find((r) => r.source_id === c.root_id)!.content,
      "shared_fact",
    ),
  );
  expect((await capture("personal_chat", rid)).memories).toMatchObject([
    { id: mid, field: "shared" },
  ]);
  expect((await capture("personal_chat", other)).memories).toEqual([]);
  await as(third);
  await expect(
    v("select public.shared_memory_state($1) v", [rid]),
  ).rejects.toThrow("FORBIDDEN");
});
it("joint patterns require both confirmations, not two votes by the same member", async () => {
  await fixture();
  await grant(["relationship_wish_cards"], owner, "space_memory", rid);
  await grant(["relationship_wish_cards"], peer, "space_memory", rid);
  await card("shared evidence one", "2026-10-20");
  await card("shared evidence two", "2026-10-21");
  await card("shared evidence three", "2026-10-22");
  let pattern: Job | null = null;
  for (let n = 0; n < 6; n++) {
    const j = (await claim())!,
      c = await context(j);
    if (c.job_kind === "shared_pattern") {
      pattern = j;
      break;
    }
    await finish(
      j,
      plan(
        c,
        c.records.find((r) => r.source_id === c.root_id)!.content,
        "shared_fact",
      ),
    );
  }
  expect(pattern).not.toBeNull();
  const c = await context(pattern!);
  const p = plan(c, "shared tentative pattern", "pattern");
  p.context_tag = "communication";
  const mid = await finish(pattern!, p);
  await as();
  await v("select public.manage_shared_memory($1,$2,'confirm',1) v", [
    rid,
    mid,
  ]);
  await v("select public.manage_shared_memory($1,$2,'confirm',1) v", [
    rid,
    mid,
  ]);
  await root();
  expect(
    await v(
      "select confirmation_state v from private.memory_units where id=$1",
      [mid],
    ),
  ).toBe("candidate");
  await as(peer);
  await v("select public.manage_shared_memory($1,$2,'confirm',1) v", [
    rid,
    mid,
  ]);
  await root();
  expect(
    await v(
      "select confirmation_state v from private.memory_units where id=$1",
      [mid],
    ),
  ).toBe("confirmed");
});
it("shared pages expose patterns only and overview counts stay scoped to the viewer", async () => {
  const { id } = await sharedPattern();
  await as();
  const state = await v<{
    member_count: number;
    items: { id: string; type: string }[];
  }>("select public.shared_memory_state($1) v", [rid]);
  expect(state.member_count).toBe(2);
  expect(state.items).toMatchObject([{ id, type: "pattern" }]);
  const list = await v<
    { relationship_id: string; pattern_count: number; pending_count: number }[]
  >("select public.shared_memory_overview() v");
  expect(list.find((s) => s.relationship_id === rid)).toMatchObject({
    pattern_count: 1,
    pending_count: 1,
  });
  await as(third);
  expect(
    (
      await v<{ relationship_id: string }[]>(
        "select public.shared_memory_overview() v",
      )
    ).map((s) => s.relationship_id),
  ).toEqual([other]);
});
it.each(["edit", "delete"])(
  "a shared pattern follows a source %s without a separate forget action",
  async (action) => {
    const { id, sources } = await sharedPattern();
    await as();
    await v("select public.manage_shared_memory($1,$2,'confirm',1) v", [
      rid,
      id,
    ]);
    await as(peer);
    await v("select public.manage_shared_memory($1,$2,'confirm',1) v", [
      rid,
      id,
    ]);
    for (const action of ["archive", "forget"]) {
      await expect(
        v("select public.manage_shared_memory($1,$2,$3,2) v", [
          rid,
          id,
          action,
        ]),
      ).rejects.toThrow("INVALID_ACTION");
    }
    expect(
      (await capture("personal_chat", rid)).memories.some((m) => m.id === id),
    ).toBe(true);
    await root();
    if (action === "delete")
      await db.query("delete from public.relationship_wish_cards where id=$1", [
        sources[1],
      ]);
    else
      await db.query(
        "update public.relationship_wish_cards set public_content='changed shared experience' where id=$1",
        [sources[1]],
      );
    expect(await v("select private.memory_unit_valid($1) v", [id])).toBe(false);
    await as();
    expect(
      await v("select public.shared_memory_state($1)->'items' v", [rid]),
    ).toEqual([]);
    expect(
      (await capture("personal_chat", rid)).memories.some((m) => m.id === id),
    ).toBe(false);
    const next = (await claim())!;
    const fresh = await context(next);
    expect(
      fresh.records.some((r) => r.content === "shared walk after dinner two"),
    ).toBe(false);
    if (action === "edit") {
      expect(
        fresh.records.some((r) => r.content === "changed shared experience"),
      ).toBe(true);
      const p = plan(
        fresh,
        "Updated pattern based on the changed records",
        "pattern",
      );
      p.context_tag = "communication";
      // Survivor jobs first rebuild their deterministic root index. The pattern
      // remains absent until a fresh model candidate has actually been committed.
      if (fresh.job_kind === "shared_pattern") await finish(next, p);
      else
        await finish(
          next,
          plan(
            fresh,
            fresh.records.find((r) => r.source_id === fresh.root_id)!.content,
            "shared_fact",
          ),
        );
      let rebuilt = fresh.job_kind === "shared_pattern";
      for (let n = 0; n < 8 && !rebuilt; n++) {
        const job = (await claim())!;
        const input = await context(job);
        if (input.job_kind === "shared_pattern") {
          const replacement = plan(
            input,
            "Updated pattern based on the changed records",
            "pattern",
          );
          replacement.context_tag = "communication";
          await finish(job, replacement);
          rebuilt = true;
        } else {
          await finish(
            job,
            plan(
              input,
              input.records.find((r) => r.source_id === input.root_id)!.content,
              "shared_fact",
            ),
          );
        }
      }
      expect(rebuilt).toBe(true);
      await as();
      expect(
        await v("select public.shared_memory_state($1)->'items' v", [rid]),
      ).toMatchObject([
        {
          content: "Updated pattern based on the changed records",
          confirmation_state: "candidate",
          confirmed_by_me: false,
        },
      ]);
    }
  },
);
it("every model input remains a pattern dependency, even when not quoted as evidence", async () => {
  const { id, neighbour } = await sharedPattern(true);
  await root();
  expect(
    await v(
      "select count(*)::int v from private.memory_sources where memory_id=$1",
      [id],
    ),
  ).toBe(4);
  await db.query(
    "update public.relationship_wish_cards set public_content='edited unrelated neighbour' where id=$1",
    [neighbour],
  );
  expect(await v("select private.memory_unit_valid($1) v", [id])).toBe(false);
});
it("one-member shared memory reports membership rather than waiting for a nonexistent peer grant", async () => {
  await fixture();
  await root();
  await db.query(
    "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
    [rid, peer],
  );
  await as();
  expect(
    await v("select public.shared_memory_state($1) v", [rid]),
  ).toMatchObject({ member_count: 1, peer_enabled: false, items: [] });
});
it("a heart message index cites only its root and has no invitation response status", async () => {
  await fixture();
  await grant(["relationship_wish_cards"], owner, "space_memory", rid);
  await grant(["relationship_wish_cards"], peer, "space_memory", rid);
  const invitation = await card("separate invitation", "2026-10-20");
  const message = await card("thank you for walking with me", "2026-10-21");
  await root();
  await db.query(
    "update public.relationship_wish_cards set kind='message' where id=$1",
    [message],
  );
  let mid = "";
  for (let n = 0; n < 4; n++) {
    const j = (await claim())!;
    const c = await context(j);
    const root = c.records.find((r) => r.source_id === c.root_id)!;
    const saved = await finish(j, plan(c, root.content, "shared_fact"));
    if (c.root_id === message) {
      mid = saved;
      break;
    }
  }
  expect(mid).not.toBe("");
  expect(
    await v(
      "select jsonb_agg(source_id) v from private.memory_sources where memory_id=$1",
      [mid],
    ),
  ).toEqual([message]);
  expect(
    await v<string>("select private.shared_memory_text($1) v", [mid]),
  ).toBe("心里话：thank you for walking with me");
  expect(
    await v(
      "select private.extraction_record('relationship_wish_cards',$1)->>'kind' v",
      [message],
    ),
  ).toBe("message");
  await db.query(
    "update public.relationship_wish_cards set public_content='changed separate invitation' where id=$1",
    [invitation],
  );
  expect(await v("select private.memory_unit_valid($1) v", [mid])).toBe(true);
});
it("shared memory enters the buffered chat projection and peer withdrawal rejects its atomic commit", async () => {
  await fixture();
  await grant(["relationship_wish_cards"], owner, "space_memory", rid);
  await grant(["relationship_wish_cards"], peer, "space_memory", rid);
  await card();
  const j = (await claim())!,
    c = await context(j);
  await finish(j, plan(c, c.records[0].content, "shared_fact"));
  const request = uuid();
  await as();
  const chat = await v<{ mode: string; token: string }>(
    "select public.begin_chat_request($1,$2,null,'synthetic question') v",
    [request, rid],
  );
  expect(chat.mode).toBe("buffered");
  await root();
  const input = await v<{ confirmed_memories: { field: string }[] }>(
    "select public.chat_request_context($1,$2,$3) v",
    [owner, request, chat.token],
  );
  expect(input.confirmed_memories.map((x) => x.field)).toEqual(["shared"]);
  await as(peer);
  await v(
    "select public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards']) v",
    [rid],
  );
  await root();
  await expect(
    v(
      "select public.finish_chat_request($1,$2,$3,'synthetic question','synthetic response') v",
      [owner, request, chat.token],
    ),
  ).rejects.toThrow("STALE_CONTEXT");
});
it.each(["revoke", "membership", "withdraw-card"])(
  "shared %s invalidates context and never changes the original business fact",
  async (action) => {
    await fixture();
    await grant(["relationship_wish_cards"], owner, "space_memory", rid);
    await grant(["relationship_wish_cards"], peer, "space_memory", rid);
    const source = await card();
    const j = (await claim())!,
      c = await context(j);
    if (action === "revoke") {
      await as(peer);
      await v(
        "select public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards']) v",
        [rid],
      );
    }
    if (action === "membership") {
      await root();
      await db.query(
        "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
        [rid, peer],
      );
      await db.query(
        "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
        [rid, peer],
      );
    }
    if (action === "withdraw-card") {
      await root();
      await db.query(
        "update public.relationship_wish_cards set status='withdrawn' where id=$1",
        [source],
      );
    }
    await expect(
      finish(j, plan(c, c.records[0].content, "shared_fact")),
    ).rejects.toThrow("STALE_CONTEXT");
    await root();
    expect(
      await v(
        "select count(*)::int v from public.relationship_wish_cards where id=$1",
        [source],
      ),
    ).toBe(1);
  },
);
it("new privileged extraction RPCs and ledgers reject browser/service direct access", async () => {
  await fixture();
  await as();
  await expect(v("select public.claim_extraction_job() v")).rejects.toThrow();
  await expect(
    v("select public.start_negotiation_generation($1,$2,1,$3) v", [
      owner,
      rid,
      uuid(),
    ]),
  ).rejects.toThrow("permission denied");
  await expect(v("select * from private.extraction_usage")).rejects.toThrow();
  await root();
  await db.exec("set role service_role");
  await expect(
    v("select * from private.extraction_snapshots"),
  ).rejects.toThrow();
});
it("a closed source grant rejects before consulting any extraction body adapter", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!;
  await as();
  await v(
    "select public.set_memory_consent('source_memory',false,null,array['personal_items']) v",
  );
  await root();
  await db.exec(
    "begin;alter function private.extraction_record(text,uuid) rename to extraction_record_hidden;",
  );
  try {
    await expect(context(j)).rejects.toThrow("STALE_CONTEXT");
  } finally {
    await db.exec("rollback");
  }
});
it("accepted agreements are current business indices and completion edits invalidate the old index", async () => {
  await fixture();
  const sources = ["relationship_wish_cards", "lightweight_agreements"];
  await grant(sources, owner, "space_memory", rid);
  await grant(sources, peer, "space_memory", rid);
  const source = await card("synthetic agreement", "2026-10-20", "accepted");
  await root();
  const agreement = await v<string>(
    "insert into public.lightweight_agreements(card_id,relationship_id,title) values($1,$2,'synthetic agreement') returning id v",
    [source, rid],
  );
  const j = (await claim())!,
    c = await context(j);
  expect(c.records[0].source_table).toBe("lightweight_agreements");
  const mid = await finish(j, plan(c, c.records[0].content, "shared_fact"));
  expect((await capture("personal_chat", rid)).memories[0].content).toContain(
    "待完成",
  );
  await root();
  await db.query(
    "update public.lightweight_agreements set sender_done=true where id=$1",
    [agreement],
  );
  expect(await v("select private.memory_unit_valid($1) v", [mid])).toBe(false);
});
it("shared facts stay in the space and old clients cannot independently forget or archive them", async () => {
  await fixture();
  const sources = ["relationship_wish_cards", "lightweight_agreements"];
  await grant(sources, owner, "space_memory", rid);
  await grant(sources, peer, "space_memory", rid);
  const source = await card("shared alias evidence", "2026-10-20", "accepted");
  await root();
  const agreement = await v<string>(
    "insert into public.lightweight_agreements(card_id,relationship_id,title) values($1,$2,'shared alias evidence') returning id v",
    [source, rid],
  );
  const j = (await claim())!,
    c = await context(j),
    mid = await finish(j, plan(c, c.records[0].content, "shared_fact"));
  await as(peer);
  for (const action of ["forget", "archive"]) {
    await expect(
      v("select public.manage_shared_memory($1,$2,$3,1) v", [rid, mid, action]),
    ).rejects.toThrow("INVALID_ACTION");
  }
  expect(
    await v<{ items: unknown[] }>("select public.shared_memory_state($1) v", [
      rid,
    ]),
  ).toMatchObject({ items: [] });
  await root();
  expect(
    await v(
      "select count(*)::int v from private.memory_suppressions where owner_id=$1",
      [peer],
    ),
  ).toBe(0);
  expect(
    await v(
      "select private.memory_source_authorization('relationship_wish_cards',$1) v",
      [source],
    ),
  ).not.toBeNull();
  expect(
    await v("select title v from public.lightweight_agreements where id=$1", [
      agreement,
    ]),
  ).toBe("shared alias evidence");
});
it("agreed proposal indices never read private drafts and stop on proposal changes", async () => {
  await fixture();
  await grant(["proposals"], owner, "space_memory", rid);
  await grant(["proposals"], peer, "space_memory", rid);
  await root();
  const n = await v<string>(
    "insert into public.negotiations(relationship_id,created_by,topic,status) values($1,$2,'synthetic','AGREED') returning id v",
    [rid, owner],
  );
  await db.query(
    "insert into public.negotiation_contributions(negotiation_id,user_id,private_draft) values($1,$2,'PRIVATE NEVER EXTRACT')",
    [n, owner],
  );
  const source = await v<string>(
    "insert into public.proposals(negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status) values($1,$2,1,'joint accepted fact','public detail','public rationale','[]','agreed') returning id v",
    [n, rid],
  );
  const j = (await claim())!,
    c = await context(j);
  expect(JSON.stringify(c)).not.toContain("PRIVATE NEVER EXTRACT");
  const mid = await finish(j, plan(c, "joint accepted fact", "shared_fact"));
  await root();
  await db.query(
    "update public.proposals set status='invalidated' where id=$1",
    [source],
  );
  expect(await v("select private.memory_unit_valid($1) v", [mid])).toBe(false);
});
for (const table of ["lightweight_agreements", "proposals"] as const) {
  it.each(["edit", "delete", "withdraw", "parent"])(
    `${table}: %s invalidates a pending checked index commit`,
    async (action) => {
      await fixture();
      await grant([table], owner, "space_memory", rid);
      await grant([table], peer, "space_memory", rid);
      await root();
      let parent: string, source: string;
      if (table === "lightweight_agreements") {
        parent = await card("joint literal", "2026-10-20", "accepted");
        await root();
        source = await v<string>(
          "insert into public.lightweight_agreements(card_id,relationship_id,title) values($1,$2,'joint literal') returning id v",
          [parent, rid],
        );
      } else {
        parent = await v<string>(
          "insert into public.negotiations(relationship_id,created_by,topic,status) values($1,$2,'synthetic','AGREED') returning id v",
          [rid, owner],
        );
        source = await v<string>(
          "insert into public.proposals(negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status) values($1,$2,1,'joint literal','public detail','public rationale','[]','agreed') returning id v",
          [parent, rid],
        );
      }
      const j = (await claim())!,
        c = await context(j);
      expect(c.records[0].source_table).toBe(table);
      if (action === "withdraw") {
        await as(peer);
        await v(
          "select public.set_memory_consent('space_memory',false,$1,$2::text[]) v",
          [rid, [table]],
        );
      } else {
        await root();
        if (action === "delete")
          await db.query(`delete from public.${table} where id=$1`, [source]);
        else if (action === "edit")
          await db.query(
            `update public.${table} set title='changed joint fact' where id=$1`,
            [source],
          );
        else if (table === "lightweight_agreements")
          await db.query(
            "update public.relationship_wish_cards set status='withdrawn' where id=$1",
            [parent],
          );
        else
          await db.query(
            "update public.negotiations set current_version=2 where id=$1",
            [parent],
          );
      }
      await expect(
        finish(j, plan(c, c.records[0].content, "shared_fact")),
      ).rejects.toThrow("STALE_CONTEXT");
    },
  );
}
it("confirm keeps existing inferences; only an explicit replace action supersedes one", async () => {
  await fixture();
  await grant();
  await memo();
  let j = (await claim())!,
    c = await context(j);
  const first = await finish(j, plan(c, "first goal"));
  await as();
  await v("select public.manage_memory($1,'confirm') v", [first]);
  await memo("second supporting source");
  j = (await claim())!;
  c = await context(j);
  const second = await finish(j, plan(c, "second goal"));
  await as();
  await v("select public.manage_memory($1,'confirm') v", [second]);
  await root();
  expect(
    await v("select lifecycle_state v from private.memory_units where id=$1", [
      first,
    ]),
  ).toBe("active");
  await memo("third supporting source");
  j = (await claim())!;
  c = await context(j);
  const replacement = await finish(j, plan(c, "replacement goal"));
  await as();
  await v("select public.manage_memory($1,'replace') v", [replacement]);
  await root();
  expect(
    await v(
      "select count(*)::int v from private.memory_units where owner_id=$1 and lifecycle_state='archived'",
      [owner],
    ),
  ).toBe(1);
});
it("source ranges do not enrol historical raw records without an explicit since date", async () => {
  await fixture();
  const source = await memo();
  await root();
  await db.query(
    "update private.source_revisions set origin_at=now()-interval '2 days' where source_table='personal_items' and source_id=$1",
    [source],
  );
  await as();
  await v(
    "select public.set_memory_consent('source_memory',true,null,array['personal_items']) v",
  );
  expect(await claim()).toBeNull();
  await grant();
  expect(await claim()).not.toBeNull();
});
it("formal deletion clears new extraction counters and negotiation metadata", async () => {
  await fixture();
  await grant();
  await memo();
  const j = (await claim())!;
  await context(j);
  const n = await ready(),
    request = uuid();
  await generation(n, request);
  await as();
  await v("select public.request_account_deletion() v");
  await root();
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 second' where user_id=$1",
    [owner],
  );
  await v("select public.execute_account_deletion($1) v", [owner]);
  expect(
    await v(
      "select count(*)::int v from private.extraction_usage where owner_id=$1",
      [owner],
    ),
  ).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.negotiation_memory_snapshots where processing_epochs ? $1",
      [owner],
    ),
  ).toBe(0);
});

async function ready() {
  await root();
  const id = uuid();
  await db.query(
    "insert into public.negotiations(id,relationship_id,created_by,topic,status) values($1,$2,$3,'synthetic','READY')",
    [id, rid, owner],
  );
  await db.query(
    "insert into public.negotiation_contributions(negotiation_id,user_id,private_draft,approved_brief,consent_version,approved_at) values($1,$2,'PRIVATE DRAFT MARKER','approved A',1,now()),($1,$3,'PEER DRAFT MARKER','approved B',1,now())",
    [id, owner, peer],
  );
  return id;
}
async function generation(
  nid: string,
  id: string,
  action = "claim",
  result: object | null = null,
) {
  await root();
  return v<{
    briefs?: unknown;
    shared_facts?: unknown;
    proposalId?: string;
    existing?: boolean;
  }>("select public.generation_action($1,$2,$3,1,$4,$5) v", [
    action,
    owner,
    nid,
    id,
    result,
  ]);
}
const proposal = {
  title: "synthetic proposal",
  description: "synthetic",
  rationale_public: "synthetic",
  tasks: [],
  privacy_risk_flag: false,
};
it("negotiation start charges only a winning new request and a paid failed ID cannot regenerate", async () => {
  await fixture();
  const n = await ready(),
    id = uuid();
  const start = async (request = id, nid = n) => {
    await root();
    return v<{ existing?: boolean }>(
      "select public.start_negotiation_generation($1,$2,1,$3) v",
      [owner, nid, request],
    );
  };
  expect((await start()).existing).not.toBe(true);
  expect(await start()).toEqual({ existing: true });
  await expect(start(uuid())).rejects.toThrow("CONFLICT");
  expect(
    await v("select calls v from private.ai_usage where user_id=$1", [owner]),
  ).toBe(1);
  await generation(n, id, "fail");
  expect(await start()).toEqual({ existing: true });
  expect(
    await v("select status v from public.negotiations where id=$1", [n]),
  ).toBe("READY");
  const other = await ready();
  await expect(start(id, other)).rejects.toThrow("CONFLICT");
  await root();
  await db.query(
    "update private.ai_usage set last_call=now()-interval '1 minute' where user_id=$1",
    [owner],
  );
  await start(uuid());
  expect(
    await v("select calls v from private.ai_usage where user_id=$1", [owner]),
  ).toBe(2);
});
it("rate-limited negotiation start rolls back its claim and memory snapshot", async () => {
  await fixture();
  const n = await ready(),
    id = uuid();
  await db.query(
    "insert into private.ai_usage(user_id,calls,last_call) values($1,30,now()-interval '1 minute')",
    [owner],
  );
  await expect(
    v("select public.start_negotiation_generation($1,$2,1,$3) v", [
      owner,
      n,
      id,
    ]),
  ).rejects.toThrow("RATE_LIMITED");
  expect(
    await v("select status v from public.negotiations where id=$1", [n]),
  ).toBe("READY");
  expect(
    await v(
      "select count(*)::int v from private.negotiation_memory_snapshots where request_id=$1",
      [id],
    ),
  ).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.negotiation_charges where request_id=$1",
      [id],
    ),
  ).toBe(0);
});
it("negotiation receives limited signals, never raw preferences or drafts, and duplicate claims never regenerate", async () => {
  await fixture();
  await as();
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    {
      conflict: "先冷静一下，再回来聊",
      tone: "温柔一点，给我鼓励",
      avoid: "CUSTOM PRIVATE PREFERENCE",
    },
  ]);
  const n = await ready(),
    id = uuid(),
    c = await generation(n, id);
  expect(JSON.stringify(c)).toContain("pause_then_return");
  expect(JSON.stringify(c)).not.toContain("CUSTOM PRIVATE PREFERENCE");
  expect(JSON.stringify(c)).not.toContain("DRAFT MARKER");
  expect(JSON.stringify(c)).not.toContain("先冷静一下");
  expect(await generation(n, id)).toEqual({ existing: true });
  await generation(n, id, "finish", proposal);
});
it("preference withdrawal during negotiation rejects the old proposal commit", async () => {
  await fixture();
  await as();
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { tone: "温柔一点，给我鼓励" },
  ]);
  const n = await ready(),
    id = uuid();
  await generation(n, id);
  await as();
  await v("select public.set_personal_preference_analysis(false) v");
  await expect(generation(n, id, "finish", proposal)).rejects.toThrow(
    "STALE_CONTEXT",
  );
});
it("negotiation commits record memory dependencies and subsequent withdrawal stops AI reuse", async () => {
  await fixture();
  await as();
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { tone: "温柔一点，给我鼓励" },
  ]);
  const n = await ready(),
    id = uuid();
  await generation(n, id);
  const result = await generation(n, id, "finish", proposal);
  await root();
  expect(
    await v("select private.context_artifact_valid('proposal',$1) v", [
      result.proposalId,
    ]),
  ).toBe(true);
  await as();
  await v("select public.set_personal_preference_analysis(false) v");
  await root();
  expect(
    await v("select private.context_artifact_valid('proposal',$1) v", [
      result.proposalId,
    ]),
  ).toBe(false);
});
