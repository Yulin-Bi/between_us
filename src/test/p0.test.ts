import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { beforeAll, afterAll, it, expect } from 'vitest';
import { readProfile, profileSchema } from '../features/auth/profile-data';
import { avatarCatalog } from '../features/auth/avatar-catalog';

const A='30000000-0000-0000-0000-000000000001', B='30000000-0000-0000-0000-000000000002';
let db:PGlite;
async function as(uid:string,sql:string){await db.exec(`reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false)`);return db.query(sql);}
async function action(uid:string,act:string,payload:object){await as(uid,'select 1');return (await db.query<{result:{id:string}}>('select public.relationship_action($1,$2) result',[act,payload])).rows[0].result;}
type Invite={id:string;status:string;expires_at:string;short_code:string|null};
async function list(uid:string,rid:string){return ((await as(uid,`select public.list_relationship_invites('${rid}') invites`)).rows[0] as {invites:Invite[]}).invites;}
beforeAll(async()=>{
 db=new PGlite();
 await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}');`);
 for(const file of readdirSync('supabase/migrations').sort()){
  if(file==='202610220013_p0_invites_retire_manual.sql'){
   await db.exec(`insert into public.ai_permissions(owner_id,scope,enabled) values('${A}','memo',true);
    insert into public.private_insights(owner_id,scope,permission_version,content,source_count) values('${A}','memo',1,'legacy content',1);`);
  }
  const sql=readFileSync('supabase/migrations/'+file,'utf8');
  if(file==='202612140115_retire_empty_tables.sql'){
    // Upgrade from a populated legacy installation must stop, preserving history and ACLs.
    await expect(db.exec(sql)).rejects.toThrow('RETIRED_TABLE_HAS_DATA');
    await db.exec('rollback');
    continue;
  }
  await db.exec(sql);
 }
},30000);
afterAll(async()=>{await db?.close();});

it('syncs profile metadata atomically without allowing clients to update profile ids',async()=>{
 await db.exec('reset role');
 await db.query('update auth.users set raw_user_meta_data=$1 where id=$2',[{zhijian_profile:{nickname:'Synced',avatar:7}},A]);
 expect((await db.query<{display_name:string}>('select display_name from public.profiles where id=$1',[A])).rows[0].display_name).toBe('Synced');
 await db.exec('begin');
 await db.query('update auth.users set raw_user_meta_data=$1 where id=$2',[{zhijian_profile:{nickname:'Rollback',avatar:6}},A]);
 await db.exec('rollback');
 expect((await db.query<{display_name:string}>('select display_name from public.profiles where id=$1',[A])).rows[0].display_name).toBe('Synced');
 await as(A,'select 1');
 await expect(db.query('insert into public.profiles(id,display_name) values($1,$2) on conflict(id) do update set id=excluded.id,display_name=excluded.display_name',[A,'Bad'])).rejects.toThrow();
 await db.exec('reset role');
});

it('all catalog avatars survive save/read, while a stale index preserves the valid nickname',()=>{
 for(let avatar=0;avatar<avatarCatalog.length;avatar++){
  const saved=profileSchema.parse({nickname:'保留昵称',avatar});
  expect(readProfile(saved)).toEqual(saved);
 }
 expect(profileSchema.safeParse({nickname:'保留昵称',avatar:avatarCatalog.length}).success).toBe(false);
 expect(readProfile({nickname:'保留昵称',avatar:99})).toEqual({nickname:'保留昵称',avatar:0});
 expect(readProfile({nickname:null,avatar:7})).toEqual({nickname:'知间朋友',avatar:7});
});

it('retiring manual RPCs preserves existing private history and permits its deletion',async()=>{
 expect((await as(A,'select content from public.private_insights')).rows).toEqual([{content:'legacy content'}]);
 expect((await as(B,'select content from public.private_insights')).rows).toEqual([]);
 await db.exec('reset role');
 expect((await db.query("select to_regprocedure('public.set_ai_permission(text,boolean)') as permission,to_regprocedure('public.save_insight_admin(uuid,text,uuid,integer,text,integer)') as save")).rows).toEqual([{permission:null,save:null}]);
 await as(A,'delete from public.private_insights');
 expect((await as(A,'select content from public.private_insights')).rows).toEqual([]);
});

it('invites expose safe metadata only; nonmembers, anonymous and closed-space access are denied',async()=>{
 const rid=(await action(A,'create',{name:'invite-test',type:'friend'})).id;
 expect(await list(A,rid)).toEqual([]);
 await action(A,'invite',{relationshipId:rid,tokenHash:'b'.repeat(64)});
 const rows=await list(A,rid);
 expect(rows).toHaveLength(1);expect(rows[0].status).toBe('pending');
 expect(Object.keys(rows[0]).sort()).toEqual(['id','created_at','expires_at','used_at','revoked_at','short_code','status'].sort());
 expect(rows[0]).not.toHaveProperty('token_hash');
 await expect(list(B,rid)).rejects.toThrow('FORBIDDEN');
 await db.exec('reset role;set role anon');
 await expect(db.query('select public.list_relationship_invites($1)',[rid])).rejects.toThrow();
 await expect(as(A,'select * from public.relationship_invites')).rejects.toThrow();
 await action(A,'revoke-invite',{relationshipId:rid});
 expect((await list(A,rid))[0].status).toBe('revoked');
 expect((await list(A,rid))[0].short_code).toBeNull();
 await expect(action(B,'accept',{tokenHash:'b'.repeat(64)})).rejects.toThrow('INVITE_EXPIRED_OR_USED');
 await action(A,'invite',{relationshipId:rid,tokenHash:'c'.repeat(64)});
 await action(B,'accept',{tokenHash:'c'.repeat(64)});
 expect((await list(B,rid)).some(i=>i.status==='accepted')).toBe(true);
 await action(A,'leave',{relationshipId:rid});
 await expect(list(A,rid)).rejects.toThrow('FORBIDDEN');
});

it('expired invitations and bounded newest history remain visible',async()=>{
 const rid=(await action(A,'create',{name:'expired-test',type:'friend'})).id;
 await action(A,'invite',{relationshipId:rid,tokenHash:'d'.repeat(64)});
 await db.exec('reset role');
 await db.query("update public.relationship_invites set expires_at=now()-interval '1 minute' where relationship_id=$1",[rid]);
 expect((await list(A,rid))[0].status).toBe('expired');
 for(let i=0;i<11;i++)await action(A,'invite',{relationshipId:rid,tokenHash:i.toString(16).padStart(64,'0')});
 const rows=await list(A,rid);expect(rows).toHaveLength(10);expect(rows[0].status).toBe('pending');
});
