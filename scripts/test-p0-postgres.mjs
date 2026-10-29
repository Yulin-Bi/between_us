import { spawn } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import assert from 'node:assert/strict';

// Only a purpose-created local container and a disposable database are permitted.
const container='between-p0-validation';
const phase=process.argv.includes('--p0a')?'p0a':'all';
const database=`p0_validation_${Date.now()}`;
const A='82000000-0000-0000-0000-000000000001';
const B='82000000-0000-0000-0000-000000000002';
const lit=x=>`'${String(x).replaceAll("'","''")}'`;
function launch(db,application='p0-test'){
 const child=spawn('docker',['exec','-i','-e',`PGAPPNAME=${application}`,container,'psql','-X','-q','-A','-t','-v','ON_ERROR_STOP=1','-U','postgres','-d',db],{windowsHide:true});
 let stdout='',stderr='';
 const listeners=new Set();
 child.stdout.on('data',b=>{stdout+=b;for(const f of listeners)f(stdout);});
 child.stderr.on('data',b=>{stderr+=b;});
 const done=new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>{child.kill();reject(Error('Local postgres test timed out'));},30000);
  child.on('error',e=>{clearTimeout(timer);reject(e);});
  child.on('close',code=>{clearTimeout(timer);if(code===0)resolve(stdout.trim());else reject(Error(stderr||stdout));});
 });
 return {child,done,waitFor(marker){return new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>{listeners.delete(check);reject(Error(`Missing test barrier: ${marker}`));},10000);
  const check=s=>{if(s.includes(marker)){clearTimeout(timer);listeners.delete(check);resolve();}};
  listeners.add(check);check(stdout);
 });}};
}
async function sql(text,application='p0-test',db=database){const p=launch(db,application);p.child.stdin.end(text);return p.done;}
const scalar=async text=>JSON.parse(await sql(text));
const user=(uid,text)=>`begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(uid)};${text};commit;`;
let passed=0;
async function test(name,fn){await fn();passed++;console.log(`PASS ${name}`);}
async function fixture(){
 await sql(`delete from private.advice_jobs;delete from public.private_notes;delete from private.advice_source_events;delete from public.relationship_advice_settings;delete from public.deletion_requests;${phase==='all'?'delete from private.memory_units;delete from private.memory_outbox;delete from private.memory_consents;':''}`);
 const rid=randomUUID();
 await sql(`insert into public.relationships(id,name,type,created_by) values(${lit(rid)},'synthetic','friend',${lit(A)});insert into public.relationship_members(relationship_id,user_id) values(${lit(rid)},${lit(A)}),(${lit(rid)},${lit(B)});`);
 return rid;
}
async function insert(rid){const id=randomUUID();await sql(`insert into public.private_notes(id,owner_id,relationship_id,content) values(${lit(id)},${lit(A)},${lit(rid)},'synthetic')`);return id;}
const claim=()=>scalar("select coalesce(public.claim_advice_job(),'null'::jsonb)");
const finish=(j,title='synthetic')=>scalar(`select to_jsonb(public.publish_relationship_advice(${lit(j.id)},${lit(j.token)},${title===null?'null':lit(title)},${title===null?'null':"'synthetic body'"}))`);
async function waitForLock(app){
 for(let i=0;i<30;i++){
  if(await scalar(`select to_jsonb(count(*)::int) from pg_stat_activity where application_name=${lit(app)} and wait_event_type='Lock'`))return;
  await new Promise(r=>setTimeout(r,20));
 }
 throw Error('Expected competing transaction to wait on the write gate');
}
let created=false;
try{
 await sql(`create database ${database}`, 'p0-bootstrap','postgres');created=true;
 await sql(`do $$begin if not exists(select 1 from pg_roles where rolname='anon') then create role anon;end if;if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated;end if;if not exists(select 1 from pg_roles where rolname='service_role') then create role service_role bypassrls;end if;end$$;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values(${lit(A)}),(${lit(B)});`);
 for(const file of readdirSync('supabase/migrations').sort()){
  if(file>='202610290054_single_advice_pipeline.sql')continue; // Historical P0 protocol; current advice concurrency uses test-p4-postgres.mjs.
  if(phase==='p0a'&&file>'202610270040_ai_source_protocol.sql')continue;
  await sql(readFileSync(`supabase/migrations/${file}`,'utf8'));
 }
 console.log(`Applied ${phase==='p0a'?'P0a':'all'} migrations to disposable PostgreSQL database`);
 await test('late commit with an older created_at remains pending after a later event was acknowledged',async()=>{
  const rid=await fixture();const early=launch(database,'p0-late');
  early.child.stdin.write("begin;select 'TRANSACTION_STARTED';\n");await early.waitFor('TRANSACTION_STARTED');
  await insert(rid);const first=await claim();assert(first);assert.equal(await finish(first,null),true);
  const lateId=randomUUID();
  early.child.stdin.end(`insert into public.private_notes(id,owner_id,relationship_id,content) values(${lit(lateId)},${lit(A)},${lit(rid)},'late synthetic');commit;`);await early.done;
  assert.equal(await scalar(`select to_jsonb(count(*)::int) from private.advice_source_events where source_id=${lit(lateId)} and processed_at is null`),1);
  await sql("update public.relationship_advice_settings set last_analyzed_at=now()-interval '25 hours'");
  const second=await claim();assert(second);assert.equal(await finish(second),true);
 });
 await test('a worker waits for an uncommitted source write and then reads its committed revision',async()=>{
  const rid=await fixture();const id=await insert(rid);const held=launch(database,'p0-writer');
  held.child.stdin.write(`begin;update public.private_notes set content='new synthetic' where id=${lit(id)};select 'WRITE_HELD';\n`);await held.waitFor('WRITE_HELD');
  const waiting=sql("select coalesce(public.claim_advice_job(),'null'::jsonb)",'p0-waiting-claim');
  await waitForLock('p0-waiting-claim');held.child.stdin.end('commit;');await held.done;
  const j=JSON.parse(await waiting);assert(j);
  const ctx=await scalar(`select public.advice_job_context(${lit(j.id)},${lit(j.token)})`);
  assert.equal(ctx.emotions[0].content,'new synthetic');assert.equal(await finish(j),true);
 });
 await test('two simultaneous claims never own the same source batch',async()=>{
  const rid=await fixture();await insert(rid);
  const results=await Promise.all([claim(),claim()]);assert.equal(results.filter(Boolean).length,1);
 });
 await test('a pending disable wins over a later publish and cannot be overwritten by its watermark',async()=>{
  const rid=await fixture();await insert(rid);const j=await claim();assert(j);
  const held=launch(database,'p0-revoke');held.child.stdin.write(`begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(A)};select public.set_advice_setting(${lit(rid)},false);select 'REVOKE_HELD';\n`);await held.waitFor('REVOKE_HELD');
  const pending=sql(`select to_jsonb(public.publish_relationship_advice(${lit(j.id)},${lit(j.token)},'synthetic','synthetic'))`,'p0-waiting-publish');
  await waitForLock('p0-waiting-publish');held.child.stdin.end('commit;');await held.done;
  assert.equal(JSON.parse(await pending),false);
  assert.equal(await scalar(`select to_jsonb(enabled) from public.relationship_advice_settings where relationship_id=${lit(rid)} and owner_id=${lit(A)}`),false);
 });
 await test('deleting just one of two actual inputs prevents the entire old result from publishing',async()=>{
  const rid=await fixture();const id=await insert(rid);await insert(rid);const j=await claim();assert(j);
  await sql(`delete from public.private_notes where id=${lit(id)}`);assert.equal(await finish(j),false);
 });
 await test('membership leave/rejoin and consent close/reopen cannot satisfy an old snapshot',async()=>{
  const rid=await fixture();await insert(rid);const j=await claim();assert(j);
  await sql(`delete from public.relationship_members where relationship_id=${lit(rid)} and user_id=${lit(B)};insert into public.relationship_members(relationship_id,user_id) values(${lit(rid)},${lit(B)});`);
  assert.equal(await finish(j,null),false);
 });
 if(phase==='all')await test('a memory write waiting behind a consent withdrawal fails closed',async()=>{
  const rid=await fixture();await insert(rid);
  await sql(user(A,`select public.set_memory_consent('profile_memory',true,${lit(rid)},array['private_notes'],'2000-01-01')`));
  const e=await scalar("select public.claim_memory_event()");assert(e);
  const held=launch(database,'p0-memory-revoke');held.child.stdin.write(`begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(A)};select public.set_memory_consent('profile_memory',false,${lit(rid)},array['private_notes']);select 'MEMORY_REVOKE_HELD';\n`);await held.waitFor('MEMORY_REVOKE_HELD');
  const pending=sql(`select public.commit_memory_event(${lit(e.id)},${lit(e.token)},'synthetic','preference')`,'p0-waiting-memory').then(v=>({ok:true,value:v}),e=>({ok:false,error:e}));
  await waitForLock('p0-waiting-memory');held.child.stdin.end('commit;');await held.done;
  const result=await pending;assert.equal(result.ok,false);assert.match(String(result.error),/STALE_CONTEXT/);
  assert.equal(await scalar('select to_jsonb(count(*)::int) from private.memory_units'),0);
 });
 await test('actual PostgreSQL privileges deny raw memory reads and client worker calls',async()=>{
  await assert.rejects(sql(`set role service_role;select * from private.${phase==='all'?'memory_units':'source_revisions'}`),/permission denied/);
  await assert.rejects(sql(user(A,'select public.claim_advice_job()')),/permission denied/);
  await assert.rejects(sql('set role anon;select public.claim_advice_job()'),/permission denied/);
 });
 console.log(`PASS ${passed} real PostgreSQL concurrency/privilege scenarios`);
}finally{
 if(created)await sql(`drop database ${database} with (force)`,'p0-cleanup','postgres');
}
