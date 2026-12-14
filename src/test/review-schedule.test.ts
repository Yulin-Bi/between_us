import { PGlite } from '@electric-sql/pglite';
import { readFileSync,readdirSync } from 'node:fs';
import { beforeAll,afterAll,it,expect } from 'vitest';
const A='20000000-0000-0000-0000-000000000001',B='20000000-0000-0000-0000-000000000002',C='20000000-0000-0000-0000-000000000003';
let db:PGlite;
async function as(uid:string,sql:string){await db.exec(`reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false)`);return db.query(sql);}
async function admin<T>(sql:string,args:unknown[]=[]){await db.exec('reset role');return db.query<T>(sql,args);}
type Job={id:string;token:string};
async function claim(){return (await admin<{job:Job|null}>('select public.claim_review_job() job')).rows[0].job;}
// Move the enrolment as well as the due date to simulate an elapsed cycle.
async function due(scope='memo'){await admin(`update public.ai_permissions set next_run_at=now()-interval '1 day',processing_since=now()-interval '30 days' where owner_id=$1 and scope=$2`,[A,scope]);}
const answer={title:'生活来信',summary:'合成回顾',advice:'留一点时间休息'};
beforeAll(async()=>{db=new PGlite();await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}');`);for(const file of readdirSync('supabase/migrations').sort()){
 if(file==='202610210011_fixed_review_cadence.sql'){
  await db.exec(`insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled,cadence_days,next_run_at) values('${C}','emotion',true,true,3,now()+interval '3 days');
   insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status) values
   ('${C}','emotion',1,now()-interval '6 days',now()-interval '3 days','done'),
   ('${C}','emotion',1,now()-interval '3 days',now(),'running');
   insert into public.personal_reviews(job_id,owner_id,scope,title,summary,advice,source_count,period_start,period_end)
   select id,owner_id,scope,'saved','saved','saved',1,period_start,period_end from public.review_jobs where owner_id='${C}' and status='done';`);
 }
 if(file==='202610210012_continuous_reviews.sql') await db.exec(`insert into public.personal_items(owner_id,kind,content) values('${C}','memo',repeat('x',2000));`);
 await db.exec(readFileSync('supabase/migrations/'+file,'utf8'));
}await db.exec(`delete from public.ai_permissions where owner_id in ('${A}','${B}')`);},30000);
afterAll(async()=>{await db?.close();});
it('legacy long records survive migration and status updates; new text cannot bypass 520',async()=>{
 expect((await as(C,'select char_length(content) as length from public.personal_items')).rows).toEqual([{length:2000}]);
 await as(C,"update public.personal_items set completed_at=now(),kind='todo'");
 await expect(as(C,"insert into public.personal_items(kind,content) values('memo',repeat('x',521))")).rejects.toThrow('RECORD_TOO_LONG');
 await expect(as(C,"update public.personal_items set content=repeat('y',521)")).rejects.toThrow('RECORD_TOO_LONG');
 expect((await as(C,'select char_length(content) as length from public.personal_items')).rows).toEqual([{length:2000}]);
 await as(C,'delete from public.personal_items');
});
it('preserves an existing schedule and its completed letters while adding new defaults',async()=>{
 const row=(await as(C,"select cadence_days,enabled,auto_enabled,version,extract(isodow from next_run_at at time zone 'Asia/Shanghai')::int as isodow,(next_run_at at time zone 'Asia/Shanghai')::date-(now() at time zone 'Asia/Shanghai')::date as offset from public.ai_permissions where scope='emotion'")).rows[0] as {cadence_days:number;enabled:boolean;auto_enabled:boolean;version:number;isodow:number;offset:number};
 expect(row).toMatchObject({cadence_days:14,enabled:true,auto_enabled:true,version:1,isodow:7});
 expect(row.offset).toBeGreaterThanOrEqual(9);
 expect(row.offset).toBeLessThanOrEqual(15);
 expect((await as(C,'select status from public.review_jobs order by period_end')).rows).toEqual([{status:'done'},{status:'cancelled'}]);
 expect((await as(C,'select title from public.personal_reviews')).rows).toEqual([{title:'saved'}]);
 await admin('delete from public.review_jobs where owner_id=$1',[C]);
 await admin('delete from public.ai_permissions where owner_id=$1',[C]);
});
it('调度器未就绪时不能启用，客户端不能篡改状态',async()=>{
 expect((await as(A,'select ready from public.review_runtime')).rows[0]).toMatchObject({ready:false});
 await expect(as(A,"select public.configure_review('memo',true)")).rejects.toThrow('SCHEDULER_UNAVAILABLE');
 await expect(as(B,'update public.review_runtime set ready=true')).rejects.toThrow();
 await admin('update public.review_runtime set ready=true');
});
it('手动授权不升级为自动；固定双周周六/周日8点排期且重复开启不推迟',async()=>{
 await admin("insert into public.ai_permissions(owner_id,scope,enabled) values($1,'memo',true)",[A]);await due();expect(await claim()).toBeNull();
 await expect(as(A,"select public.configure_review('memo',true,2)")).rejects.toThrow();
 const offsets: Record<string, number> = {};
 for(const [scope,expectedDow] of [['memo',6],['emotion',7]] as const){
  await as(A,`select public.configure_review('${scope}',true)`);
  const p=(await as(A,`select cadence_days,auto_enabled,extract(hour from next_run_at at time zone 'Asia/Shanghai') as hour,extract(isodow from next_run_at at time zone 'Asia/Shanghai')::int as isodow,(next_run_at at time zone 'Asia/Shanghai')::date-(now() at time zone 'Asia/Shanghai')::date as offset from public.ai_permissions where scope='${scope}'`)).rows[0] as {cadence_days:number;auto_enabled:boolean;hour:string;isodow:number;offset:number};
  expect(p).toMatchObject({cadence_days:14,auto_enabled:true,hour:'8',isodow:expectedDow});
  offsets[scope]=p.offset;
  const before=(await as(A,`select version,next_run_at from public.ai_permissions where scope='${scope}'`)).rows;
  await as(A,`select public.configure_review('${scope}',true)`);
  expect((await as(A,`select version,next_run_at from public.ai_permissions where scope='${scope}'`)).rows).toEqual(before);
 }
 expect(offsets.memo).toBeGreaterThanOrEqual(8);
 expect(offsets.memo).toBeLessThanOrEqual(14);
 expect(offsets.emotion).toBe(offsets.memo+1);
 await expect(admin("update public.ai_permissions set cadence_days=3 where owner_id=$1",[A])).rejects.toThrow();

 await expect(as(B,"update public.ai_permissions set auto_enabled=true")).rejects.toThrow();await expect(as(A,'select public.claim_review_job()')).rejects.toThrow();
});
it('领取幂等、无记录跳过、不计费、不产生假回顾',async()=>{
 await due();const j=(await claim())!;expect(j).not.toBeNull();expect(await claim()).toBeNull();
 const context=(await admin<{data:{records:unknown[]}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;expect(context.records).toEqual([]);
 await admin('select public.finish_review_job($1,$2,null,0,$3)',[j.id,j.token,[]]);
 expect((await as(A,'select * from public.personal_reviews')).rows).toHaveLength(0);expect((await admin('select * from private.ai_usage')).rows).toHaveLength(0);
 await due();expect(await claim()).toBeNull();
});
it('结果只本人可读、不能伪造、撤销清理且阻止迟到结果',async()=>{
 await admin('delete from public.review_jobs');await due();const j=(await claim())!;
 await admin("insert into public.personal_items(owner_id,kind,content,updated_at) select $1,'memo','synthetic',period_end-interval '1 hour' from public.review_jobs where id=$2",[A,j.id]);
 const context=(await admin<{data:{records:unknown[]}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;expect(context.records).toHaveLength(1);
 await admin('select public.finish_review_job($1,$2,$3,1,$4)',[j.id,j.token,answer,[]]);
 expect((await as(A,'select * from public.personal_reviews')).rows).toHaveLength(1);
 expect((await as(B,'select * from public.personal_reviews')).rows).toHaveLength(0);expect((await as(C,'select * from public.review_jobs')).rows).toHaveLength(0);
 await expect(as(A,`select public.finish_review_job('${j.id}','${j.token}','{}',1,'{}')`)).rejects.toThrow();
 await expect(admin('select public.finish_review_job($1,$2,$3,1,$4)',[j.id,j.token,answer,[]])).rejects.toThrow('CONFLICT');
 await as(A,"select public.configure_review('memo',true)");expect((await as(A,'select * from public.personal_reviews')).rows).toHaveLength(1);
 await as(A,"select public.configure_review('memo',false)");expect((await as(A,'select * from public.personal_reviews')).rows).toHaveLength(0);
 await as(A,"select public.configure_review('memo',true)");
 await expect(admin('select public.finish_review_job($1,$2,$3,1,$4)',[j.id,j.token,answer,[]])).rejects.toThrow('FORBIDDEN');
});
it('关闭取消进行中任务；失败最多三次且旧租约无效',async()=>{
 await admin('delete from public.review_jobs');await due();let j=(await claim())!;const old=j;
 await as(A,"select public.configure_review('memo',false)");
 await expect(admin('select public.review_job_context($1,$2)',[j.id,j.token])).rejects.toThrow('FORBIDDEN');
 await as(A,"select public.configure_review('memo',true)");
 await admin('delete from public.review_jobs');await due();j=(await claim())!;
 for(let i=0;i<3;i++){await admin("select public.fail_review_job($1,$2,'MODEL_UNAVAILABLE')",[j.id,j.token]);await admin("update public.review_jobs set retry_at=now()-interval '1 second'");const next=await claim();if(i===2)expect(next).toBeNull();else{expect(next!.token).not.toBe(j.token);j=next!;}}
 await expect(admin('select public.review_job_context($1,$2)',[old.id,old.token])).rejects.toThrow();
});
it('情绪自动回顾不读取其他成员；无成员身份不能保存',async()=>{
 await as(A,"select public.configure_review('emotion',true)");await due('emotion');const j=(await claim())!;
 const space=(await as(A,"select public.relationship_action('create','{\"name\":\"test\",\"type\":\"friend\"}') as space")).rows[0] as {space:{id:string}};
 await as(A,`select public.relationship_action('invite','{"relationshipId":"${space.space.id}","tokenHash":"${'b'.repeat(64)}"}')`);
 await as(B,`select public.relationship_action('accept','{"tokenHash":"${'b'.repeat(64)}"}')`);
 await admin("insert into public.private_notes(owner_id,relationship_id,content,updated_at) select $1,$2,'B secret',period_end-interval '1 hour' from public.review_jobs where id=$3",[B,space.space.id,j.id]);
 expect((await admin<{data:{records:unknown[]}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data.records).toHaveLength(0);
 await admin("insert into public.private_notes(owner_id,relationship_id,content,updated_at) select $1,$2,'A note',period_end-interval '1 hour' from public.review_jobs where id=$3",[A,space.space.id,j.id]);
 expect((await admin<{data:{records:unknown[]}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data.records).toHaveLength(1);
 await admin('select public.finish_review_job($1,$2,$3,1,$4)',[j.id,j.token,answer,[space.space.id]]);
 expect((await as(B,'select * from public.personal_reviews')).rows).toHaveLength(0);
 await as(A,'select public.erase_private_data()');
 expect((await as(A,'select * from public.review_jobs')).rows).toHaveLength(0);expect((await as(A,'select * from public.personal_reviews')).rows).toHaveLength(0);
});

it('full cycle includes more than 20 records and prior result; foreign or inaccessible prior results are excluded',async()=>{
 await as(A,"select public.configure_review('memo',true)");
  // Simulate two full cycles under this same grant, including the previous
  // letter's permission snapshot. A freshly renewed grant cannot import it.
  await admin("update public.ai_permissions set processing_since=now()-interval '30 days' where owner_id=$1 and scope='memo'",[A]);
 await admin('delete from public.review_jobs');
 await admin('delete from public.personal_items where owner_id=$1',[A]);
 await admin("insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status) select $1,'memo',version,now()-interval '14 days',now()-interval '7 days','done' from public.ai_permissions where owner_id=$1 and scope='memo'",[A]);
 await admin("insert into public.personal_reviews(job_id,owner_id,scope,title,summary,advice,source_count,period_start,period_end) select id,owner_id,scope,'previous','previous summary','advice',25,period_start,period_end from public.review_jobs where owner_id=$1",[A]);
 // This synthetic prior letter has known, empty dependencies. Unknown legacy letters
 // are deliberately excluded after private source edits/erasure in earlier tests.
 await admin("select private.record_context('personal_review',id,owner_id,null,'[]') from public.personal_reviews where owner_id=$1",[A]);
  await admin("insert into private.review_input_snapshots(job_id,token,sources,memberships,processing_epoch,permissions) select id,gen_random_uuid(),'[]','{}',0,jsonb_build_object('memo',private.review_grants(owner_id)->'memo') from public.review_jobs where owner_id=$1 and scope='memo'",[A]);
 const j=(await admin<{id:string;token:string}>("insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until) select $1,'memo',version,now()-interval '7 days',now(),'running',gen_random_uuid(),now()+interval '5 minutes' from public.ai_permissions where owner_id=$1 and scope='memo' returning id,lease_token as token",[A])).rows[0];
 await admin("insert into public.personal_items(owner_id,kind,content,updated_at) select $1,'memo','record-'||n,now()-interval '1 day' from generate_series(1,25) n",[A]);
 await admin("insert into public.personal_items(owner_id,kind,content,updated_at) values($1,'memo','outside-cycle',now()-interval '8 days'),($2,'memo','foreign',now()-interval '1 day')",[A,B]);
 const get=async()=> (await admin<{data:{records:{content:string}[];previous_review:{summary:string}|null}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;
 const context=await get();expect(context.records).toHaveLength(25);expect(context.previous_review?.summary).toBe('previous summary');
 expect(context.records.some(r=>['foreign','outside-cycle'].includes(r.content))).toBe(false);
 await admin("update public.personal_reviews set relationship_ids=array[gen_random_uuid()] where owner_id=$1",[A]);
 expect((await get()).previous_review).toBeNull();
 await admin('select public.finish_review_job($1,$2,$3,25,$4)',[j.id,j.token,answer,[]]);
 expect((await as(A,"select source_count from public.personal_reviews where job_id='"+j.id+"'")).rows).toEqual([{source_count:25}]);
});

it('补跑从授权起点开始，以计划时间为界连续覆盖三个周期',async()=>{
  await admin('delete from public.review_jobs');
  await admin('delete from public.personal_items where owner_id=$1',[A]);
  await as(A,"select public.configure_review('memo',true)");
  await admin(`with first as (select private.next_biweekly_review_at('memo',now()-interval '44 days') t)
    update public.ai_permissions set next_run_at=first.t,processing_since=first.t-interval '15 days 7 hours'
    from first where owner_id=$1 and scope='memo'`,[A]);
  await admin(`insert into public.personal_items(owner_id,kind,content,created_at,updated_at)
    select owner_id,'memo','first-day record number '||n,processing_since,processing_since
    from public.ai_permissions cross join generate_series(1,4)n where owner_id=$1 and scope='memo'`,[A]);
  for (let i=0;i<3;i++) {
    const j=(await claim())!;
    const context=(await admin<{data:{records:unknown[]}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;
    expect(context.records).toHaveLength(i===0 ? 4 : 0);
    await admin('select public.finish_review_job($1,$2,null,0,$3)',[j.id,j.token,[]]);
  }
  expect(await claim()).toBeNull();
  const intervals=await admin(`select period_start=coalesce(lag(period_end) over (order by period_end),p.processing_since) contiguous,
    extract(isodow from period_end at time zone 'Asia/Shanghai')::int dow from public.review_jobs j
    join public.ai_permissions p using(owner_id,scope) where j.owner_id=$1 and j.scope='memo'`,[A]);
  expect(intervals.rows).toEqual(Array(3).fill({contiguous:true,dow:6}));
});

it('有效记录门禁：少于 4 条有效记录或不足 60 字时 gate.eligible 为 false 且不消耗 AI 额度',async()=>{
 await as(A,"select public.configure_review('memo',true)");
 await admin('delete from public.review_jobs');
 await admin('delete from public.personal_items where owner_id=$1',[A]);
 await admin('delete from private.ai_usage where user_id=$1',[A]);
 await due('memo');
 const j=(await claim())!;
 expect(j).not.toBeNull();
 // 3 short records + 2 single-char noise items -> below threshold (4 valid records & 60 non-ws chars)
 await admin("insert into public.personal_items(owner_id,kind,content,updated_at) select $1,'memo',v,period_end-interval '1 hour' from public.review_jobs, unnest(array['买牛奶','早点睡','去散步','好','嗯']) v where id=$2",[A,j.id]);
 const low=(await admin<{data:{records:unknown[];gate:{min_records:number;min_chars:number;valid_records:number;valid_chars:number;eligible:boolean}}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;
 expect(low.records).toHaveLength(5);
 expect(low.gate).toMatchObject({min_records:4,min_chars:60,valid_records:3,eligible:false});
 expect((await admin('select * from private.ai_usage where user_id=$1',[A])).rows).toHaveLength(0);

 // Add 2 richer records so total valid records >= 4 and valid chars >= 60
 await admin("insert into public.personal_items(owner_id,kind,content,updated_at) select $1,'memo',v,period_end-interval '30 minutes' from public.review_jobs, unnest(array['这周把项目收尾了，周五晚上和朋友去吃了热腾腾的牛肉火锅，感觉整个人轻松不少','周六上午去公园慢跑了五公里，阳光特别好，回来顺手买了一束小雏菊放在桌边']) v where id=$2",[A,j.id]);
 const ok=(await admin<{data:{gate:{valid_records:number;valid_chars:number;eligible:boolean}}}>('select public.review_job_context($1,$2) data',[j.id,j.token])).rows[0].data;
 expect(ok.gate.valid_records).toBe(5);
 expect(ok.gate.valid_chars).toBeGreaterThanOrEqual(60);
 expect(ok.gate.eligible).toBe(true);
 expect((await admin<{calls:number}>('select calls from private.ai_usage where user_id=$1',[A])).rows[0].calls).toBe(1);

 // Claiming also keeps next_run_at pinned to Saturday 08:00 CST
 const nextSched=(await as(A,"select extract(isodow from next_run_at at time zone 'Asia/Shanghai')::int as isodow,extract(hour from next_run_at at time zone 'Asia/Shanghai')::int as hour from public.ai_permissions where scope='memo'")).rows[0];
 expect(nextSched).toEqual({isodow:6,hour:8});
 await admin('select public.finish_review_job($1,$2,$3,5,$4)',[j.id,j.token,answer,[]]);
});
