import type { PGlite } from "@electric-sql/pglite";

// Only the migration owner can seed historical start dates. Keep the claimed
// subject, and always restore the test client role before exercising the app.
export async function seedMemoryConsent(
  db: PGlite,
  sql: string,
  args: unknown[] = [],
) {
  await db.exec("reset role");
  try {
    await db.query(sql, args);
  } finally {
    await db.exec("set role authenticated");
  }
}

export async function changeAdvice(
  db: PGlite,
  space: string,
  enabled: boolean,
) {
  await db.query(
    `select public.apply_advice_settings(auth.uid(), jsonb_build_array(jsonb_build_object(
      'relationship_id', $1::uuid, 'enabled', $2::boolean,
      'expected_version', coalesce((select version from public.relationship_advice_settings
        where owner_id=auth.uid() and relationship_id=$1),0))))`,
    [space, enabled],
  );
}

export async function changeMemory(
  db: PGlite,
  relationship_id: string | null,
  update: { enabled: boolean } | { sources: Record<string, boolean> },
) {
  const scope = relationship_id ? "space_memory" : "source_memory";
  const { rows } = await db.query<{ version: number }>(
    `select (c->>'version')::int as version from jsonb_array_elements(public.list_memory_consents()) c
      where c->>'purpose'=$1 and (c->>'relationship_id')::uuid is not distinct from $2::uuid`,
    [scope, relationship_id],
  );
  const edit = {
    scope,
    relationship_id,
    expected_version: rows[0]?.version ?? 0,
    ...update,
  };
  await db.query("select public.apply_memory_consents(auth.uid(),$1::jsonb)", [
    JSON.stringify([edit]),
  ]);
}
