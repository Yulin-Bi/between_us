import { createClient } from 'supabase-js';
import { z } from 'zod';
import { createLLMProvider } from '../_shared/llm.ts';
import { ApiError } from '../_shared/errors.ts';
import { generateContinuousReview } from '../_shared/review-context.ts';

const jobSchema=z.object({id:z.uuid(),token:z.uuid()});
const adviceContextSchema=z.object({emotions:z.array(z.object({content:z.string(),mood:z.string()})).min(1).max(50)});
const contextSchema=z.object({scope:z.enum(['memo','emotion']),records:z.array(z.record(z.string(),z.unknown())),previous_review:z.record(z.string(),z.unknown()).nullable(),relationship_ids:z.array(z.uuid()),period_start:z.string(),period_end:z.string()});
// Machine-only endpoint. User JWTs do not authorize scheduler access.
Deno.serve(async req=>{
 if(req.method!=='POST')return new Response(null,{status:405});
 const secret=Deno.env.get('REVIEW_WORKER_SECRET');
 if(!secret)return new Response(null,{status:503});
 const provided=req.headers.get('x-review-secret')??'';
 const hash=async(value:string)=>new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value)));
 const [a,b]=await Promise.all([hash(secret),hash(provided)]);
 let diff=0;for(let i=0;i<a.length;i++)diff|=a[i]^b[i];
 if(diff!==0)return new Response(null,{status:401});
 const url=Deno.env.get('SUPABASE_URL'),key=Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
 if(!url||!key)return new Response(null,{status:503});
 const db=createClient(url,key,{auth:{persistSession:false,autoRefreshToken:false}});
 let done=0,skipped=0,failed=0;
 // Two independent jobs per invocation; large cycles use bounded prompt batches.
 for(let index=0;index<2;index++){
  const claimed=await db.rpc('claim_review_job');
  if(claimed.error)return Response.json({code:'QUEUE_UNAVAILABLE'},{status:503});
  if(!claimed.data)break;
  const job=jobSchema.parse(claimed.data);
  try {
   const input=await db.rpc('review_job_context',{jid:job.id,token:job.token});
   if(input.error)throw new ApiError(input.error.message.includes('RATE_LIMITED')?'RATE_LIMITED':'FORBIDDEN');
   const context=contextSchema.parse(input.data);
   const result=await generateContinuousReview(context,createLLMProvider());
   const saved=await db.rpc('finish_review_job',{jid:job.id,token:job.token,result,item_count:context.records.length,rids:context.relationship_ids});
   if(saved.error)throw new ApiError('CONFLICT');
   if(result)done++;else skipped++;
  }catch(error){
   const marked=await db.rpc('fail_review_job',{jid:job.id,token:job.token,code:error instanceof ApiError?error.code:'MODEL_UNAVAILABLE'});
   if(marked.error)return Response.json({code:'QUEUE_UNAVAILABLE'},{status:503});
   failed++;
  }
 }
 // Durable events are acknowledged only with the checked commit, including null advice.
 // A page is bounded at 50; later pages remain pending for the next eligible daily run.
 let adviceGenerated=0;
 for(let index=0;index<2;index++){
  const claimed=await db.rpc('claim_advice_job',{p_limit:50});
  if(claimed.error||!claimed.data)break;
  const job=jobSchema.parse(claimed.data);
  try{
   const input=await db.rpc('advice_job_context',{p_job:job.id,p_token:job.token});
   if(input.error)throw new ApiError('FORBIDDEN');
   const context=adviceContextSchema.parse(input.data);
   const advice=await createLLMProvider().relationshipAdvice(context);
   const saved=await db.rpc('publish_relationship_advice',{
    p_job:job.id,p_token:job.token,p_title:advice?.title??null,p_body:advice?.body??null});
   if(saved.error)throw new ApiError('CONFLICT');
   if(saved.data&&advice)adviceGenerated++;
  }catch{
   await db.rpc('fail_advice_job',{p_job:job.id,p_token:job.token});
  }
 }
 // P0 governance cleanup only. Extraction/embeddings remain disabled until P3.
 const cleanup=await db.rpc('purge_memory_batch',{p_limit:100});
 const memoryPurged=cleanup.error?0:cleanup.data;
 // ── 账号注销：执行到期的「删除私人数据并注销」（匿名化注销）──
 // 顺序：先删库内数据 → 匿名化封禁账号 → 移除请求行；任一步失败保留请求行，下一轮重试（全程幂等）。
 let deletions=0;
 try{
  const {data:due,error:dueError}=await db.from('deletion_requests')
   .select('user_id').lte('scheduled_at',new Date().toISOString()).limit(5);
  if(!dueError&&due){
   for(const raw of due as unknown[]){
    try{
     const req=z.object({user_id:z.uuid()}).parse(raw);
     const {error:execError}=await db.rpc('execute_account_deletion',{p_user:req.user_id});
     if(execError)continue;
     // 匿名化 + 封禁：不删 auth.users 行，共享物件（created_by/卡片收发）外键无需重指派。
     const {error:authError}=await db.auth.admin.updateUserById(req.user_id,{
      email:`deleted-${req.user_id}@anonymized.invalid`,
      password:crypto.randomUUID(),
      ban_duration:'876000h',
     });
     if(authError)continue;
     const {error:doneError}=await db.rpc('complete_account_deletion',{p_user:req.user_id});
     if(!doneError)deletions++;
    }catch{/* next request */}
   }
  }
 }catch{/* best-effort */}
 return Response.json({done,skipped,failed,adviceGenerated,deletions,memoryPurged});
});
