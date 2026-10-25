import { createClient } from 'supabase-js';
import { z } from 'zod';
import { createLLMProvider } from '../_shared/llm.ts';
import { ApiError } from '../_shared/errors.ts';
import { generateContinuousReview } from '../_shared/review-context.ts';

const jobSchema=z.object({id:z.uuid(),token:z.uuid()});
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
 // ── 关系建议：每日独立分析（有新情绪时才调用模型）──
 let adviceGenerated=0;
 try{
  const cutoff=new Date(Date.now()-24*60*60*1000).toISOString();
  const {data:pending,error:pendingError}=await db
   .from('relationship_advice_settings')
   .select('id,relationship_id,owner_id,last_analyzed_at')
   .eq('enabled',true)
   .or(`last_analyzed_at.is.null,last_analyzed_at.lt.${cutoff}`)
   .limit(2);
  if(!pendingError&&pending){
   for(const setting of pending){
    try{
     const {data:members}=await db.from('relationship_members')
      .select('user_id').eq('relationship_id',setting.relationship_id)
      .neq('user_id',setting.owner_id).limit(1);
     const target=members?.[0]?.user_id;
     if(!target){await db.from('relationship_advice_settings').update({last_analyzed_at:new Date().toISOString()}).eq('id',setting.id);continue;}
     const since=setting.last_analyzed_at??new Date(Date.now()-7*24*60*60*1000).toISOString();
     const {data:notes}=await db.from('private_notes')
      .select('content,mood,created_at')
      .eq('owner_id',setting.owner_id)
      .eq('relationship_id',setting.relationship_id)
      .gte('created_at',since)
      .order('created_at',{ascending:true})
      .limit(50);
     if(!notes?.length){
      await db.from('relationship_advice_settings').update({last_analyzed_at:new Date().toISOString()}).eq('id',setting.id);
      continue;
     }
     const llm=createLLMProvider();
     const advice=await llm.relationshipAdvice({
      emotions:notes.map(n=>({content:n.content,mood:n.mood})),
     });
     if(advice){
      await db.from('relationship_advice').insert({
       relationship_id:setting.relationship_id,
       source_user_id:setting.owner_id,
       target_user_id:target,
       title:advice.title,
       advice:advice.body,
      });
      adviceGenerated++;
     }
     await db.from('relationship_advice_settings').update({last_analyzed_at:new Date().toISOString()}).eq('id',setting.id);
    }catch{/* continue with next setting */}
   }
  }
 }catch{/* advice processing is best-effort */}
 return Response.json({done,skipped,failed,adviceGenerated});
});
