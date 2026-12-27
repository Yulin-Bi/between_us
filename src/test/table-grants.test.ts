import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const migration = "202612140101_table_grants.sql";
const sql = (file: string) =>
  readFileSync("supabase/migrations/" + file, "utf8");
const tables = [
  "personal_items",
  "ai_permissions",
  "contribution_versions",
  "personal_reviews",
  "private_insights",
  "review_jobs",
  "review_runtime",
];
const deletable = ["personal_items", "private_insights", "personal_reviews"];
const editable = ["completed_at", "content", "due_at", "kind", "repeat_rule"];

describe.each(["minimal", "supabase"])(
  "101 table privileges with %s defaults",
  (baseline) => {
    const broad = baseline === "supabase";
    const owner = crypto.randomUUID(),
      peer = crypto.randomUUID();
    let db: PGlite;
    let defaultsBefore: unknown[];
    let inherited: string[];
    async function root() {
      await db.exec("reset role; reset request.jwt.claim.sub");
    }
    async function actor(uid: string) {
      await root();
      await db.exec("set role authenticated");
      await db.query("select set_config('request.jwt.claim.sub',$1,false)", [
        uid,
      ]);
    }
    async function defaults() {
      return (
        await db.query(`select defaclrole::regrole::text, defaclobjtype, defaclacl::text
      from pg_default_acl where defaclnamespace='public'::regnamespace
      order by defaclrole,defaclobjtype`)
      ).rows;
    }

    beforeAll(async () => {
      db = new PGlite();
      await db.exec(`
      create role anon;
      create role authenticated;
      create role service_role bypassrls;
      create role supabase_admin;
      create schema auth;
      create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
      create function auth.uid() returns uuid language sql stable as $$
        select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
      $$;
      grant usage on schema auth to authenticated;
      grant execute on function auth.uid() to authenticated;
    `);
      if (broad) {
        await db.exec(`alter default privileges for role postgres, supabase_admin
        in schema public grant all on tables to anon, authenticated`);
      }
      for (const file of readdirSync("supabase/migrations").sort()) {
        if (file >= migration) break;
        if (file.endsWith(".sql")) await db.exec(sql(file));
      }
      defaultsBefore = await defaults();
      inherited = (
        await db.query<{ name: string }>(`
      select relname as name from pg_class
      where relnamespace='public'::regnamespace and relkind in ('r','p','v')
        and has_table_privilege('anon',oid,'TRUNCATE')
        and has_table_privilege('authenticated',oid,'TRUNCATE')
      order by relname
    `)
      ).rows.map((row) => row.name);
      if (broad) {
        // Exercise a drifted column ACL as well as table-wide default grants.
        await db.exec(
          "grant update(next_occurrence_id), insert(created_at) on public.personal_items to authenticated",
        );
      }
      await db.exec(sql(migration));
      await db.query("insert into auth.users(id) values($1),($2)", [
        owner,
        peer,
      ]);
    }, 45000);
    afterAll(async () => {
      await db?.close();
    });

    it("removes inherited broad grants while preserving both roles' defaults and notices", async () => {
      await root();
      expect(inherited).toEqual(broad ? [...tables].sort() : []);
      expect(defaultsBefore).toHaveLength(broad ? 2 : 0);
      expect(await defaults()).toEqual(defaultsBefore);
      const unexpected = await db.query(`
      select relname from pg_class
      where relnamespace='public'::regnamespace and relkind in ('r','p','v','m','f')
      and ((relkind in ('r','p') and not relrowsecurity)
        or has_table_privilege('anon', oid, 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
        or has_any_column_privilege('anon',oid,'INSERT,UPDATE,REFERENCES')
        or (relname <> 'app_notices' and has_any_column_privilege('anon',oid,'SELECT'))
        or has_table_privilege('authenticated', oid, 'TRUNCATE,TRIGGER,REFERENCES')
        or (relname <> 'profiles' and has_table_privilege('authenticated',oid,'INSERT'))
        or has_table_privilege('authenticated',oid,'UPDATE'))
    `);
      expect(unexpected.rows).toEqual([]);
      await db.exec("set role anon");
      expect(
        (await db.query("select id from public.app_notices")).rows.length,
      ).toBeGreaterThan(0);
      await expect(
        db.query("select id from public.personal_items"),
      ).rejects.toMatchObject({ code: "42501" });
    });

    it("permits only the original client operations across all seven tables and columns", async () => {
      await root();
      const rows = (
        await db.query<{
          name: string;
          readable: boolean;
          deletable: boolean;
          insertable: string[];
          editable: string[];
          grantable: boolean;
        }>(
          `select c.relname as name,
      has_table_privilege('authenticated',c.oid,'SELECT') as readable,
      has_table_privilege('authenticated',c.oid,'DELETE') as deletable,
      array(select attname::text from pg_attribute where attrelid=c.oid and attnum>0 and not attisdropped
        and has_column_privilege('authenticated',c.oid,attname,'INSERT') order by attname) as insertable,
      array(select attname::text from pg_attribute where attrelid=c.oid and attnum>0 and not attisdropped
        and has_column_privilege('authenticated',c.oid,attname,'UPDATE') order by attname) as editable,
      has_table_privilege('authenticated',c.oid,'SELECT WITH GRANT OPTION, DELETE WITH GRANT OPTION')
        or has_any_column_privilege('authenticated',c.oid,'INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION') as grantable
      from pg_class c where c.relnamespace='public'::regnamespace and c.relname=any($1::text[])
      order by c.relname`,
          [tables],
        )
      ).rows;
      expect(rows).toEqual(
        [...tables].sort().map((name) => ({
          name,
          readable: true,
          deletable: deletable.includes(name),
          insertable:
            name === "personal_items" ? [...editable, "id"].sort() : [],
          editable: name === "personal_items" ? editable : [],
          grantable: false,
        })),
      );
    });

    it("keeps memo CRUD and recurring todos working without client writes to server fields", async () => {
      await actor(owner);
      const item = crypto.randomUUID();
      await db.query(
        `insert into public.personal_items(id,kind,content,completed_at,due_at,repeat_rule)
      values($1,'memo','memo',null,null,null)`,
        [item],
      );
      await db.query(
        `update public.personal_items set kind='todo',content='todo',due_at='2031-03-01',
      completed_at=null,repeat_rule='weekly' where id=$1`,
        [item],
      );
      await expect(
        db.query(
          "update public.personal_items set updated_at=now() where id=$1",
          [item],
        ),
      ).rejects.toMatchObject({ code: "42501" });
      await expect(
        db.query(
          "update public.personal_items set next_occurrence_id=null where id=$1",
          [item],
        ),
      ).rejects.toMatchObject({ code: "42501" });
      await expect(
        db.query(
          "insert into public.personal_items(kind,content,next_occurrence_id) values('todo','bad',null)",
        ),
      ).rejects.toMatchObject({ code: "42501" });
      const toggle = () =>
        db.query<{ spawned: string | null }>(
          "select public.toggle_personal_todo($1,true) #>> '{spawned,id}' as spawned",
          [item],
        );
      const spawned = (await toggle()).rows[0].spawned;
      expect(spawned).toBeTruthy();
      expect((await toggle()).rows[0].spawned).toBeNull();
      await actor(peer);
      expect(
        (await db.query("select * from public.personal_items")).rows,
      ).toEqual([]);
      expect(
        (
          await db.query(
            "delete from public.personal_items where id=$1 returning id",
            [item],
          )
        ).rows,
      ).toEqual([]);
      await actor(owner);
      expect(
        (
          await db.query(
            "select next_occurrence_id from public.personal_items where id=$1",
            [item],
          )
        ).rows,
      ).toEqual([{ next_occurrence_id: spawned }]);
      expect(
        (await db.query("delete from public.personal_items returning id")).rows,
      ).toHaveLength(2);
    });

    it("allows owner-scoped review reads and deletes, with configuration through the RPC", async () => {
      await root();
      await db.query(
        `insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status)
      select owner_id,scope,version,now()-interval '1 day',now(),'done'
      from public.ai_permissions where owner_id=$1 and scope='memo'`,
        [owner],
      );
      await db.query(
        `insert into public.personal_reviews(job_id,owner_id,scope,title,summary,advice,source_count,period_start,period_end)
      select id,owner_id,scope,'title','summary','advice',1,period_start,period_end
      from public.review_jobs where owner_id=$1`,
        [owner],
      );
      await db.query(
        `insert into public.private_insights(owner_id,scope,permission_version,content,source_count)
      select owner_id,scope,version,'insight',1 from public.ai_permissions where owner_id=$1 and scope='memo'`,
        [owner],
      );
      for (const uid of [peer, owner]) {
        await actor(uid);
        expect(
          (await db.query("select ready from public.review_runtime")).rows,
        ).toHaveLength(1);
        expect(
          (await db.query("select scope from public.ai_permissions")).rows,
        ).toHaveLength(2);
        expect(
          (await db.query("select status,period_end from public.review_jobs"))
            .rows,
        ).toHaveLength(uid === owner ? 1 : 0);
        for (const table of ["personal_reviews", "private_insights"]) {
          expect(
            (await db.query(`delete from public.${table} returning id`)).rows,
          ).toHaveLength(uid === owner ? 1 : 0);
        }
      }
      await expect(
        db.query("update public.ai_permissions set enabled=false"),
      ).rejects.toMatchObject({ code: "42501" });
      await db.query("select public.configure_review('memo',false)");
      expect(
        (
          await db.query(
            "select enabled from public.ai_permissions where scope='memo'",
          )
        ).rows,
      ).toEqual([{ enabled: false }]);
    });

    it("lets the worker inspect due accounts while clients see only their own requests", async () => {
      await actor(owner);
      await db.query("select public.request_account_deletion()");
      expect(
        (await db.query("select scheduled_at from public.deletion_requests"))
          .rows,
      ).toHaveLength(1);
      await actor(peer);
      expect(
        (await db.query("select user_id from public.deletion_requests")).rows,
      ).toHaveLength(0);
      await root();
      await db.exec("set role service_role");
      expect(
        (
          await db.query(
            "select user_id from public.deletion_requests where scheduled_at <= now()+interval '8 days' limit 5",
          )
        ).rows,
      ).toEqual([{ user_id: owner }]);
      await actor(owner);
      await db.query("select public.withdraw_account_deletion()");
    });
  },
);
