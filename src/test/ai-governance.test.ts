// Historical advice protocol through 053; current single-pipeline tests are in cross-user-advice.test.ts.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { afterAll, beforeAll, expect, it } from 'vitest';

const A='81000000-0000-0000-0000-000000000001';
const B='81000000-0000-0000-0000-000000000002';
const C='81000000-0000-0000-0000-000000000003';
let db:PGlite;
let rid:string;
let other:string;
type Job={id:string;token:string};
async function root(){await db.exec('reset role');}
async function as(uid:string){await db.exec(`reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false)`);}
async function value<T=unknown>(sql:string,params:unknown[]=[]):Promise<T>{await root();return (await db.query<{v:T}>(sql,params)).rows[0].v;}
async function note(text='synthetic note'){
 await root();return (await db.query<{id:string}>('insert into public.private_notes(owner_id,relationship_id,content) values($1,$2,$3) returning id',[A,rid,text])).rows[0].id;
}
async function claim(){return value<Job|null>('select public.claim_advice_job() v');}
async function finish(j:Job,title:string|null=null){return value<boolean>('select public.publish_relationship_advice($1,$2,$3,$4) v',[j.id,j.token,title,title?'synthetic advice':null]);}
async function baseline(){
 await root();
 await db.exec(`delete from private.advice_jobs;delete from public.private_notes;delete from public.relationship_wish_cards;delete from public.relationship_advice_settings;delete from public.relationship_advice;delete from public.deletion_requests;delete from private.memory_units;delete from private.memory_outbox;delete from private.memory_suppressions;delete from private.memory_consents;`);
}
async function consent(uid=A,purpose='profile_memory',space:string|null=rid,sources=['private_notes'],enabled=true){
 await as(uid);
 return (await db.query<{v:{id:string;version:number}}> ('select public.set_memory_consent($1,$2,$3,$4,$5) v',[purpose,enabled,space,sources,'2000-01-01'])).rows[0].v;
}
async function memory(id:string,extra?:string[]){
 const event=await value<Job|null>('select public.claim_memory_event() v');
 if(!event)throw Error('No memory event');
 const sources=extra?await value('select jsonb_agg(jsonb_build_object(\'table\',source_table,\'id\',source_id,\'revision\',revision)) v from private.source_revisions where source_id=any($1::uuid[])',[[id,...extra]]):null;
 const mid=await value<string>('select public.commit_memory_event($1,$2,$3,$4,$5) v',[event.id,event.token,'synthetic preference','preference',sources]);
 return {mid,event};
}
async function recall(space:string|null=rid,scene='personal_chat',owner=A){return value<{id:string;content:string}[]>('select public.recall_memory($1,$2,$3) v',[owner,space,scene]);}

beforeAll(async()=>{
 db=new PGlite();
 await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}');`);
 for(const file of readdirSync('supabase/migrations').sort().filter(f => f < '202610290054_single_advice_pipeline.sql'))await db.exec(readFileSync('supabase/migrations/'+file,'utf8'));
 await as(A);
 rid=(await db.query<{v:{id:string}}>(`select public.relationship_action('create','{"name":"AB synthetic","type":"friend"}') v`)).rows[0].v.id;
 other=(await db.query<{v:{id:string}}>(`select public.relationship_action('create','{"name":"AC synthetic","type":"friend"}') v`)).rows[0].v.id;
 await root();await db.query('insert into public.relationship_members(relationship_id,user_id) values($1,$2),($3,$4)',[rid,B,other,C]);
},30000);
afterAll(async()=>{await db?.close();});

it('50-event page acknowledgement preserves the other 10, including identical timestamps',async()=>{
 await baseline();
 await db.query("insert into public.private_notes(owner_id,relationship_id,content,created_at) select $1,$2,'synthetic '||n,now() from generate_series(1,60) n",[A,rid]);
 const j=(await claim())!;
 expect((await value<{emotions:unknown[]}>('select public.advice_job_context($1,$2) v',[j.id,j.token])).emotions).toHaveLength(50);
 expect(await finish(j)).toBe(true);
 expect(await finish(j)).toBe(true);
 expect(await value('select count(*)::int v from private.advice_source_events where processed_at is null and event_type=\'upsert\'')).toBe(10);
 expect(await claim()).toBeNull();
 await db.exec("update public.relationship_advice_settings set last_analyzed_at=now()-interval '25 hours'");
 const next=(await claim())!;
 expect((await value<{emotions:unknown[]}>('select public.advice_job_context($1,$2) v',[next.id,next.token])).emotions).toHaveLength(10);
 expect(await finish(next,'synthetic')).toBe(true);
 expect(await value('select count(*)::int v from public.relationship_advice')).toBe(1);
});
it('DB revisions invalidate a partially deleted or edited input set; old timestamps cannot hide edits',async()=>{
 await baseline();const n1=await note();const n2=await note();const j=(await claim())!;
 await db.query('delete from public.private_notes where id=$1',[n1]);
 expect(await finish(j,'synthetic')).toBe(false);
 const next=(await claim())!;
 await as(A);await db.query("update public.private_notes set content='edited',updated_at='2000-01-01' where id=$1",[n2]);
 expect(await finish(next)).toBe(false);
 expect(await value('select revision::int v from public.private_notes where id=$1',[n2])).toBe(2);
 await as(A);await expect(db.query('update public.private_notes set revision=1 where id=$1',[n2])).rejects.toThrow();
});
it('close/reopen and peer leave/rejoin invalidate jobs, including null-result commits',async()=>{
 await baseline();await note();const j=(await claim())!;
 await as(A);await db.query('select public.set_advice_setting($1,false)',[rid]);await db.query('select public.set_advice_setting($1,true)',[rid]);
 expect(await finish(j)).toBe(false);
 const next=(await claim())!;await db.query('delete from public.relationship_members where relationship_id=$1 and user_id=$2',[rid,B]);
 await db.query('insert into public.relationship_members(relationship_id,user_id) values($1,$2)',[rid,B]);
 expect(await finish(next,'synthetic')).toBe(false);
 expect(await value('select count(*)::int v from public.relationship_advice')).toBe(0);
});
it('expired leases are replaced and only the new lease can commit; workers do not resurrect false settings',async()=>{
 await baseline();await note();const j=(await claim())!;
 await db.query("update private.advice_jobs set lease_until=now()-interval '1 second' where id=$1",[j.id]);
 const next=(await claim())!;expect(next.id).not.toBe(j.id);expect(await finish(j)).toBe(false);
 await as(A);await db.query('select public.set_advice_setting($1,false)',[rid]);
 expect(await finish(next)).toBe(false);
 expect(await value('select enabled v from public.relationship_advice_settings where owner_id=$1 and relationship_id=$2',[A,rid])).toBe(false);
});
it('global consent uniqueness, default-off and scope/time restrictions are enforced',async()=>{
 await baseline();const n=await note();expect(await value('select public.claim_memory_event() v')).toBeNull();
 await consent(A,'profile_memory',null);const second=await consent(A,'profile_memory',null);
 expect(second.version).toBe(2);expect(await value('select count(*)::int v from private.memory_consents')).toBe(1);
 const {mid}=await memory(n);expect((await recall()).map(x=>x.id)).toContain(mid);
 expect(await recall(other)).toEqual([]);
 await as(B);expect((await db.query<{v:unknown[]}>('select public.list_own_memories() v')).rows[0].v).toEqual([]);
 await expect(db.query('select * from private.memory_units')).rejects.toThrow();
 await expect(db.query('select public.recall_memory($1,$2,$3)',[A,rid,'personal_chat'])).rejects.toThrow();
 await expect(db.query('select public.set_memory_consent($1,true,null,$2)', ['cross_user_advice',['private_notes']])).rejects.toThrow();
 await baseline();await note();await as(A);await db.query("select public.set_memory_consent('profile_memory',true,null,array['private_notes'])");
 expect(await value('select public.claim_memory_event() v')).toBeNull();
});
it('source deletion invalidates multi-source memory and its descendants before asynchronous purge',async()=>{
 await baseline();const n1=await note();const n2=await note();await consent();const {mid}=await memory(n1,[n2]);
 const artifact=crypto.randomUUID(),child=crypto.randomUUID();
 await db.query("insert into private.context_artifacts(artifact_kind,artifact_id,owner_id) values('cache',$1,$3),('cache',$2,$3)",[artifact,child,A]);
 await db.query("insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id) values('cache',$1,'memory','memory_units',$3),('cache',$2,'artifact','cache',$1)",[artifact,child,mid]);
 await db.query('delete from public.private_notes where id=$1',[n1]);expect(await recall()).toEqual([]);
 expect(await value('select count(*)::int v from private.context_artifacts where context_allowed and artifact_id=any($1::uuid[])',[[artifact,child]])).toBe(0);
 await value('select public.purge_memory_batch() v');expect(await value('select count(*)::int v from private.memory_units where id=$1',[mid])).toBe(0);
});
it('forget suppresses automatic re-extraction until the owner explicitly restores the source',async()=>{
 await baseline();const n=await note();await consent();const {mid}=await memory(n);
 await as(A);await db.query("select public.manage_memory($1,'forget')",[mid]);
 await root();await db.query("update public.private_notes set content='edited after forget' where id=$1",[n]);
 expect(await value('select public.claim_memory_event() v')).toBeNull();
 await as(B);await expect(db.query("select public.restore_memory_source('private_notes',$1)",[n])).rejects.toThrow();
 await as(A);await db.query("select public.restore_memory_source('private_notes',$1)",[n]);
 expect(await value('select public.claim_memory_event() v')).not.toBeNull();
});
it('revocation prevents in-flight memory commit, re-enabling creates a new generation',async()=>{
 await baseline();await note();await consent();const e=(await value<Job>('select public.claim_memory_event() v'));
 await consent(A,'profile_memory',rid,['private_notes'],false);
 await expect(value('select public.commit_memory_event($1,$2,$3,$4) v',[e.id,e.token,'synthetic','preference'])).rejects.toThrow('STALE_CONTEXT');
 await consent();const next=(await value<Job>('select public.claim_memory_event() v'));expect(next.id).not.toBe(e.id);
 const mid=await value<string>('select public.commit_memory_event($1,$2,$3,$4) v',[next.id,next.token,'synthetic','preference']);
 expect(await value('select public.commit_memory_event($1,$2,$3,$4) v',[next.id,next.token,'synthetic','preference'])).toBe(mid);
 await consent(A,'profile_memory',rid,['private_notes'],false);expect(await recall()).toEqual([]);
});
it('account grace pauses memory reversibly and stale generation jobs remain invalid after withdrawal',async()=>{
 await baseline();const n=await note();await consent();const {mid}=await memory(n);const j=(await claim())!;
 await as(A);await db.exec('select public.request_account_deletion()');
 expect(await value('select lifecycle_state v from private.memory_units where id=$1',[mid])).toBe('paused');
 await value('select public.purge_memory_batch() v');expect(await value('select content v from private.memory_units where id=$1',[mid])).toBe('synthetic preference');
 await expect(recall()).rejects.toThrow('FORBIDDEN');
 await as(A);await db.exec('select public.withdraw_account_deletion()');
 expect((await recall()).map(x=>x.id)).toContain(mid);expect(await finish(j)).toBe(false);
});
it('shared memory requires both current grants; one withdrawal invalidates it without changing the original card',async()=>{
 await baseline();await root();const id=crypto.randomUUID();
 await db.query("insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values($1,$2,$3,$4,'synthetic shared')",[id,rid,A,B]);
 await consent(A,'space_memory',rid,['relationship_wish_cards']);expect(await value('select public.claim_memory_event() v')).toBeNull();
 await consent(B,'space_memory',rid,['relationship_wish_cards']);const e=await value<Job>('select public.claim_memory_event() v');
 const mid=await value<string>("select public.commit_memory_event($1,$2,'synthetic shared','shared_fact') v",[e.id,e.token]);
 expect((await recall()).map(x=>x.id)).toContain(mid);
 await consent(B,'space_memory',rid,['relationship_wish_cards'],false);expect(await recall()).toEqual([]);
 expect(await value('select public_content v from public.relationship_wish_cards where id=$1',[id])).toBe('synthetic shared');
});
it('all new privileged RPCs are denied to clients and service_role cannot directly read memory tables',async()=>{
 await root();await db.exec('set role service_role');await expect(db.query('select * from private.memory_units')).rejects.toThrow();
 await as(A);await expect(db.query('select public.claim_memory_event()')).rejects.toThrow();
 await expect(db.query('select public.claim_advice_job()')).rejects.toThrow();
 await expect(db.query('select public.purge_memory_batch()')).rejects.toThrow();
 await root();await db.exec('set role anon');await expect(db.query('select public.list_own_memories()')).rejects.toThrow();
});

it('P4 uses the existing advice switch and generic recall cannot open inference sharing',async()=>{
 await baseline();const n=await note();await consent();const {mid}=await memory(n);
 await as(A);await db.query("select public.manage_memory($1,'confirm')",[mid]);
 await as(A);await db.query("select public.set_advice_setting($1,true)",[rid]);
 expect((await recall()).map(x=>x.id)).toContain(mid);
 expect(await recall(rid,'cross_user_advice')).toEqual([]);
 await consent(A,'cross_user_advice',rid,['private_notes'],false);
 expect((await recall()).map(x=>x.id)).toContain(mid);
});
it('a local profile deny overrides a global allow without erasing unrelated spaces',async()=>{
 await baseline();const n=await note();await consent(A,'profile_memory',null);await memory(n);
 await consent(A,'profile_memory',other,['private_notes'],false);
 expect(await recall()).toHaveLength(1);
 await consent(A,'profile_memory',rid,['private_notes'],false);expect(await recall()).toEqual([]);
});
it('new chat snapshots register descendants, are idempotent, and exclude invalidated memory-derived history',async()=>{
 await baseline();const n=await note();await consent();const {mid}=await memory(n);
 await as(A);const snap=(await db.query<{v:{snapshot_id:string;messages:unknown[]}}>('select public.chat_context_history($1,null) v',[rid])).rows[0].v;
 expect(snap.messages).toEqual([]);
 const tid=await value<string>("select public.save_chat_with_context($1,'synthetic question','synthetic answer') v",[snap.snapshot_id]);
 expect(await value("select public.save_chat_with_context($1,'synthetic question','synthetic answer') v",[snap.snapshot_id])).toBe(tid);
 expect(await value('select count(*)::int v from public.agent_messages where thread_id=$1',[tid])).toBe(2);
 const aid=await value<string>("select id v from public.agent_messages where thread_id=$1 and role='assistant'",[tid]);
 await db.query("insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version) select 'agent_message',$1,'memory','memory_units',id,version from private.memory_units where id=$2",[aid,mid]);
 await as(A);const inFlight=(await db.query<{v:{snapshot_id:string}}> ('select public.chat_context_history($1,$2) v',[rid,tid])).rows[0].v;
 await root();await db.query('delete from public.private_notes where id=$1',[n]);
 await expect(value("select public.save_chat_with_context($1,'question','answer') v",[inFlight.snapshot_id])).rejects.toThrow('STALE_CONTEXT');
 await as(A);const filtered=(await db.query<{v:{messages:{role:string}[]}}> ('select public.chat_context_history($1,$2) v',[rid,tid])).rows[0].v;
 expect(filtered.messages.map(m=>m.role)).toEqual(['user']);
 await as(B);await expect(db.query('select public.chat_context_history($1,$2)',[rid,tid])).rejects.toThrow();
});
it('claimed review context and finish reject account grace, source deletion and stale post-withdrawal epochs',async()=>{
 await baseline();const n=await note();await note();
 await db.query("delete from public.review_jobs where owner_id=$1",[A]);
 await db.query("delete from public.ai_permissions where owner_id=$1",[A]);
 await db.query("insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled,cadence_days) values($1,'emotion',true,true,5)",[A]);
 const j=(await db.query<Job>("insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until) values($1,'emotion',1,now()-interval '1 day',now()+interval '1 second','running',gen_random_uuid(),now()+interval '5 minutes') returning id,lease_token token",[A])).rows[0];
 expect((await value<{records:unknown[]}>('select public.review_job_context($1,$2) v',[j.id,j.token])).records).toHaveLength(2);
 await as(A);await db.exec('select public.request_account_deletion()');
 await expect(value('select public.review_job_context($1,$2) v',[j.id,j.token])).rejects.toThrow('FORBIDDEN');
 await as(A);await db.exec('select public.withdraw_account_deletion()');
 await expect(value('select public.finish_review_job($1,$2,null,0,$3) v',[j.id,j.token,[rid]])).rejects.toThrow('STALE_CONTEXT');
 await value('select public.review_job_context($1,$2) v',[j.id,j.token]);
 await db.query('delete from public.private_notes where id=$1',[n]);
 await expect(value('select public.finish_review_job($1,$2,null,0,$3) v',[j.id,j.token,[rid]])).rejects.toThrow('STALE_CONTEXT');
});
it('both peers may pause a shared memory and withdraw in either order without premature deletion',async()=>{
 await baseline();const id=crypto.randomUUID();
 await db.query("insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values($1,$2,$3,$4,'synthetic shared')",[id,rid,A,B]);
 await consent(A,'space_memory',rid,['relationship_wish_cards']);await consent(B,'space_memory',rid,['relationship_wish_cards']);
 const e=await value<Job>('select public.claim_memory_event() v');
 const mid=await value<string>("select public.commit_memory_event($1,$2,'shared synthetic','shared_fact') v",[e.id,e.token]);
 await as(A);await db.exec('select public.request_account_deletion()');
 await as(B);await db.exec('select public.request_account_deletion()');
 await as(A);await db.exec('select public.withdraw_account_deletion()');
 await value('select public.purge_memory_batch() v');
 expect(await value('select lifecycle_state v from private.memory_units where id=$1',[mid])).toBe('paused');
 await as(B);await db.exec('select public.withdraw_account_deletion()');
 expect((await recall()).map(x=>x.id)).toContain(mid);
});
it('withdrawing account deletion re-enqueues authorized work that had not yet produced a memory',async()=>{
 await baseline();await note();await consent();
 const old=await value<Job>('select public.claim_memory_event() v');
 await as(A);await db.exec('select public.request_account_deletion();select public.withdraw_account_deletion()');
 const next=await value<Job>('select public.claim_memory_event() v');expect(next.id).not.toBe(old.id);
 await expect(value("select public.commit_memory_event($1,$2,'synthetic','preference') v",[old.id,old.token])).rejects.toThrow('STALE_CONTEXT');
 expect(await value("select public.commit_memory_event($1,$2,'synthetic','preference') v",[next.id,next.token])).toBeTruthy();
});
it('shared grants bind to membership epoch and must be renewed after a peer leaves and rejoins',async()=>{
 await baseline();const id=crypto.randomUUID();
 await db.query("insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values($1,$2,$3,$4,'synthetic shared')",[id,rid,A,B]);
 await consent(A,'space_memory',rid,['relationship_wish_cards']);await consent(B,'space_memory',rid,['relationship_wish_cards']);
 const old=await value<Job>('select public.claim_memory_event() v');
 await db.query('delete from public.relationship_members where relationship_id=$1 and user_id=$2',[rid,B]);
 await db.query('insert into public.relationship_members(relationship_id,user_id) values($1,$2)',[rid,B]);
 await expect(value("select public.commit_memory_event($1,$2,'synthetic','shared_fact') v",[old.id,old.token])).rejects.toThrow('STALE_CONTEXT');
 expect(await value('select public.claim_memory_event() v')).toBeNull();
 await consent(A,'space_memory',rid,['relationship_wish_cards']);await consent(B,'space_memory',rid,['relationship_wish_cards']);
 const renewed=await value<Job>('select public.claim_memory_event() v');
 expect(await value("select public.commit_memory_event($1,$2,'synthetic','shared_fact') v",[renewed.id,renewed.token])).toBeTruthy();
});
it('erasing private data invalidates even an in-flight new chat with no existing history',async()=>{
 await baseline();await as(A);
 const snap=(await db.query<{v:{snapshot_id:string}}> ('select public.chat_context_history($1,null) v',[rid])).rows[0].v.snapshot_id;
 await db.exec('select public.erase_private_data()');
 await expect(value("select public.save_chat_with_context($1,'synthetic','synthetic') v",[snap])).rejects.toThrow('FORBIDDEN');
});
