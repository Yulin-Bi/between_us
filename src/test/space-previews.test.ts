import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const [a, b, c, pair, solo, other, closed] = Array.from({ length: 7 }, () =>
  crypto.randomUUID(),
);
const ids = [pair, solo, pair, closed, other, crypto.randomUUID()];
const migration = "202612140122_space_previews.sql";
const db = new PGlite();
const sql = (f: string) => readFileSync("supabase/migrations/" + f, "utf8");
const as = (id: string) =>
  db.exec(
    `reset role; set role authenticated; select set_config('request.jwt.claim.sub','${id}',false);`,
  );
async function value<T = unknown>(expr: string, params: unknown[] = []) {
  return (await db.query<{ v: T }>("select " + expr + " v", params)).rows[0].v;
}
type Badge = {
  members: number;
  peerAvatar: number | null;
  open: number;
  received: number;
  alerts: number;
};
type Preview = {
  items: {
    id: string;
    mine: boolean;
    peer: boolean;
    card_id: string;
    title: string;
  }[];
  open: number | null;
  emotionCount: number;
  clock: string;
};
const legacy = () =>
  value<Record<string, Badge>>("public.space_cards($1)", [ids]);
const cards = () =>
  value<Record<string, Badge>>("public.space_card_list($1)", [ids]);
const home = (id: string) => value<Preview>("public.space_home($1)", [id]);
const before = new Map<string, Record<string, Badge>>();

beforeAll(async () => {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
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
  await db.exec(`
    insert into auth.users(id) values ('${a}'),('${b}'),('${c}');
    insert into public.profiles(id,avatar) values ('${b}',2)
      on conflict(id) do update set avatar=2;
    insert into public.relationships(id,created_by,name,type) values
      ('${pair}','${a}','pair','friend'),('${solo}','${a}','solo','friend'),
      ('${closed}','${a}','closed','friend'),('${other}','${c}','other','friend');
    insert into public.relationship_members(relationship_id,user_id) values
      ('${pair}','${a}'),('${pair}','${b}'),('${solo}','${a}'),
      ('${closed}','${a}'),('${other}','${c}');
    update public.relationships set status='closed' where id='${closed}';
    insert into public.private_notes(relationship_id,owner_id,content) values
      ('${pair}','${a}','secret 1'),('${pair}','${a}','secret 2'),('${solo}','${a}','solo');
    insert into public.negotiations(relationship_id,created_by,topic,status,expires_at) values
      ('${pair}','${b}','agreement','AGREED',now()+interval '1 day'),
      ('${pair}','${b}','waiting','INVITED',now()+interval '1 day'),
      ('${pair}','${b}','expired','INVITED',now()-interval '1 day');
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
      values(gen_random_uuid(),'${pair}','${a}','${b}','invite','sent','invitation'),
            (gen_random_uuid(),'${pair}','${a}','${b}','note','sent','message');
    with inserted as (
      insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status)
      select gen_random_uuid(),'${pair}','${a}','${b}',i::text,'accepted' from generate_series(1,30)i
      returning id,relationship_id,public_content
    )
    insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done,recipient_done,created_at)
      select id,relationship_id,public_content,public_content='1',true,now()-make_interval(secs=>public_content::int)
      from inserted;
  `);
  for (const id of [a, b, c]) {
    await as(id);
    before.set(id, await legacy());
  }
  await db.exec("reset role");
  await db.exec(sql(migration));
}, 60000);
afterAll(async () => {
  await db.close();
});

it("keeps 121 compatibility, batches only requested memberships, and strips titles and note counts from the list", async () => {
  for (const id of [a, b, c]) {
    await as(id);
    expect(await legacy()).toEqual(before.get(id));
    const list = await cards();
    const expected = Object.fromEntries(
      Object.entries(before.get(id)!).map(
        ([key, { members, open, received, peerAvatar, alerts }]) => [
          key,
          { members, open, received, peerAvatar, alerts },
        ],
      ),
    );
    expect(list).toEqual(expected);
    expect(await home(closed)).toBeNull();
  }
  await as(a);
  expect(await cards()).toEqual({
    [pair]: { members: 2, open: 29, peerAvatar: 2, received: 0, alerts: 1 },
    [solo]: { members: 1, open: 0, peerAvatar: null, received: 0, alerts: 0 },
  });
  expect(
    await value("public.space_card_list(array[$1::uuid])", [solo]),
  ).toEqual({ [solo]: (await cards())[solo] });
  expect(await value("public.space_card_list(null)")).toEqual({});
  expect(await value("public.space_card_list('{}')")).toEqual({});
  expect(await home(solo)).toMatchObject({
    members: 1,
    emotionCount: 1,
    items: [],
  });
  await as(b);
  expect(await home(pair)).toMatchObject({
    received: 1,
    alerts: 0,
    emotionCount: 0,
  });
  await as(c);
  expect(await home(pair)).toBeNull();
  await expect(value("public.get_space_summary($1)", [pair])).rejects.toThrow(
    "FORBIDDEN",
  );
  await expect(value("private.space_badges($1,true)", [ids])).rejects.toThrow(
    /permission denied/,
  );
  for (const role of ["anon", "service_role"]) {
    await db.exec("reset role; set role " + role);
    await expect(home(pair)).rejects.toThrow(/permission denied/);
    await expect(cards()).rejects.toThrow(/permission denied/);
  }
});

it("matches the authorized first three rows including equal timestamps, refills after a check and refreshes the clock", async () => {
  await db.exec(
    `reset role; update public.lightweight_agreements set created_at=now() where relationship_id='${pair}';`,
  );
  await as(a);
  const first = await home(pair);
  expect(first).toMatchObject({
    members: 2,
    alerts: 1,
    received: 0,
    emotionCount: 2,
    open: null,
  });
  const full = await value<Preview>(
    "public.list_relationship_agreements($1,'ongoing',p_limit=>21)",
    [pair],
  );
  expect(full.items).toHaveLength(21);
  expect(full.items.slice(0, 3)).toMatchObject(first.items);
  expect(first.items).toHaveLength(3);
  expect(first.clock).toBe(full.clock);
  expect(first.items[0]).toMatchObject({ mine: false, peer: true });
  await as(b);
  expect((await home(pair)).items[0]).toMatchObject({
    mine: true,
    peer: false,
  });
  await as(a);
  await value(
    "public.wish_card_action('complete',jsonb_build_object('cardId',$1::uuid,'done',true))",
    [first.items[0].card_id],
  );
  const next = await home(pair);
  expect(next.clock).not.toBe(first.clock);
  expect(next.clock).toBe(await value("public.agenda_clock($1)", [pair]));
  expect(next.items.map((i) => i.id)).toEqual(
    full.items.slice(1, 4).map((i) => i.id),
  );
  expect((await cards())[pair].open).toBe(28);
});

it("checks card participants as well as membership, and returns nothing after removal", async () => {
  await db.exec(`
    reset role;
    with inserted as (
      insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status)
        values(gen_random_uuid(),'${pair}','${b}','${c}','not for A','accepted') returning *
    )
    insert into public.lightweight_agreements(card_id,relationship_id,title,created_at)
      select id,relationship_id,public_content,now()+interval '1 minute' from inserted;
  `);
  await as(a);
  expect(JSON.stringify(await home(pair))).not.toContain("not for A");
  await as(b);
  expect((await home(pair)).items[0].title).toBe("not for A");
  await db.exec(
    `reset role;delete from public.relationship_members where relationship_id='${pair}' and user_id='${b}'`,
  );
  await as(b);
  expect(await home(pair)).toBeNull();
  expect(await cards()).toEqual({});
});

it("counts all ongoing Mango invitations while only returning three and accepting a single check", async () => {
  await as(c);
  const id = await value<string>("public.ensure_companion_space()");
  for (let i = 0; i < 5; i++)
    await value(
      `public.wish_card_action('send',jsonb_build_object('relationshipId',$1::uuid,
      'requestId',gen_random_uuid(),'kind','invitation','content','walk','confirm',true))`,
      [id],
    );
  const result = await home(id);
  expect(result.open).toBe(5);
  expect(result.items).toHaveLength(3);
  await value(
    "public.wish_card_action('complete',jsonb_build_object('cardId',$1::uuid,'done',true))",
    [result.items[0].card_id],
  );
  expect((await home(id)).open).toBe(4);
});
