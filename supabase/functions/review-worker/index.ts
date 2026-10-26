import { createClient } from 'supabase-js';
import { z } from 'zod';
import { createLLMProvider } from '../_shared/llm.ts';
import { ApiError } from '../_shared/errors.ts';
import { generateContinuousReview } from '../_shared/review-context.ts';

const jobSchema=z.object({id:z.uuid(),token:z.uuid()});
const adviceSourceSchema=z.object({relationship_id:z.uuid(),source_user_id:z.uuid(),last_analyzed_at:z.string().nullable()});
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
 // ── 关系建议：默认开启；每个情绪空间每天最多分析一次，只有新情绪时才调用模型 ──
 // 资格判断统一在 pending_advice_sources()（无记录=开启 / 24h 水位 / 有新情绪 / 有对方）。
 let adviceGenerated=0;
 try{
  const {data:pending,error:pendingError}=await db.rpc('pending_advice_sources');
  if(!pendingError&&pending){
   for(const raw of pending as unknown[]){
    try{
     const source=adviceSourceSchema.parse(raw);
     // 水位取“开始读取情绪之前”的时刻：LLM 生成期间新写的情绪不会被跳过。
     const analyzedAt=new Date().toISOString();
     const markAnalyzed=()=>db.from('relationship_advice_settings')
      .upsert({relationship_id:source.relationship_id,owner_id:source.source_user_id,
               enabled:true,last_analyzed_at:analyzedAt},
              {onConflict:'relationship_id,owner_id'});
     const {data:members}=await db.from('relationship_members')
      .select('user_id').eq('relationship_id',source.relationship_id)
      .neq('user_id',source.source_user_id).limit(1);
     const target=members?.[0]?.user_id;
     if(!target){await markAnalyzed();continue;}
     const since=source.last_analyzed_at??new Date(Date.now()-24*60*60*1000).toISOString();
     const {data:notes}=await db.from('private_notes')
      .select('content,mood,created_at')
      .eq('owner_id',source.source_user_id)
      .eq('relationship_id',source.relationship_id)
      .gte('created_at',since)
      .order('created_at',{ascending:true})
      .limit(50);
     if(!notes?.length){await markAnalyzed();continue;}
     const llm=createLLMProvider();
     // 只有情绪不好时模型才返回建议；平稳/积极情绪返回 null，不写入任何内容。
     const advice=await llm.relationshipAdvice({
      emotions:notes.map(n=>({content:n.content,mood:n.mood})),
     });
     if(advice){
      // P0-03：写入前在同一事务里核验双方成员资格、建议开关与来源记录，
      // 堵住 LLM 生成期间（最长 45 秒）关闭/删除/退出仍写出结果的竞态。
      const {data:published,error:publishError}=await db.rpc('publish_relationship_advice',{
       p_source:source.source_user_id,p_relationship:source.relationship_id,p_target:target,
       p_title:advice.title,p_body:advice.body,p_since:since});
      if(publishError)continue; // 核验或写入失败：不推进水位，下一轮重试
      if(!published)continue;   // 状态已变（关闭/删除/退出）：不写入，也不推进水位
      adviceGenerated++;
     }
     await markAnalyzed();
    }catch{/* continue with next source */}
   }
  }
 }catch{/* advice processing is best-effort */}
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
 return Response.json({done,skipped,failed,adviceGenerated,deletions});
});
