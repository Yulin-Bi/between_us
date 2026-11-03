import { z } from 'zod';
import { serve,dbError } from '../_shared/http.ts';
const schema=z.discriminatedUnion('action',[
 z.object({action:z.literal('send'),relationshipId:z.uuid(),requestId:z.uuid(),content:z.string().trim().min(1).max(600),confirm:z.literal(true),kind:z.enum(['invitation','message']).default('invitation')}).strict(),
 z.object({action:z.literal('reply'),cardId:z.uuid(),decision:z.enum(['accepted','revise','declined']),note:z.string().trim().min(1).max(600).optional()}).strict(),
 z.object({action:z.literal('respond'),cardId:z.uuid(),content:z.string().trim().min(1).max(600)}).strict(),
 z.object({action:z.literal('repropose'),cardId:z.uuid(),content:z.string().trim().min(1).max(600)}).strict(),
 z.object({action:z.literal('withdraw'),cardId:z.uuid()}).strict(),
 z.object({action:z.literal('delete'),cardId:z.uuid()}).strict(),
 z.object({action:z.literal('complete'),cardId:z.uuid(),done:z.boolean()}).strict()
]);
serve(async(req,ctx)=>{const input=schema.parse(await req.json());const {data,error}=await ctx.supabase.rpc('wish_card_action',{action:input.action,payload:input});if(error)dbError(error.message);return Response.json(data);});
