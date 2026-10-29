import { ApiError } from "../errors.ts";
import type { ConfirmedMemory, MemoryScene } from "./types.ts";

const fields: Record<MemoryScene, readonly string[]> = {
  personal_chat: ["care", "conflict", "tone", "avoid", "focus"],
  memo_review: ["focus", "tone", "avoid"],
  emotion_review: ["care", "tone", "avoid"],
};
// P1 has five answers of at most 200 characters plus a field label. Include every
// selected entry so persisted dependencies exactly match the prompt; never truncate.
export function buildPreferences(scene: MemoryScene, items: ConfirmedMemory[]) {
  if (
    items.length > 5 ||
    new Set(items.map((x) => x.field)).size !== items.length ||
    items.some((x) => !fields[scene].includes(x.field)) ||
    items.reduce((n, x) => n + x.content.length, 0) > 1500
  )
    throw new ApiError("STALE_CONTEXT", 409);
  return items.map(({ field, content }) => ({ field, content }));
}
export function buildMemoryContext(scene:MemoryScene,items:ConfirmedMemory[]) {
  const preferences=items.filter(x=>x.field!=="inferred"&&x.field!=="shared");
  const inferred=items.filter(x=>x.field==="inferred"),shared=items.filter(x=>x.field==="shared");
  if(inferred.length>3||shared.length>3||(scene!=="personal_chat"&&shared.length)||items.reduce((n,x)=>n+x.content.length,0)>4200)throw new ApiError("STALE_CONTEXT",409);
  return {...(preferences.length?{confirmed_preferences:buildPreferences(scene,preferences)}:{}),
    ...(inferred.length?{personal_patterns:inferred.map(x=>({content:x.content}))}:{}),
    ...(shared.length?{shared_facts:shared.map(x=>({content:x.content}))}:{})};
}
// Personal outputs may mention the owner's dates/quotes. Check size and leaked
// internal references here; source/consent validity is checked by the commit RPC.
export function validatePersonalOutput(text: string, items: ConfirmedMemory[]) {
  if (
    !text.trim() ||
    text.length > 8000 ||
    /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(text) ||
    items.some((x) => text.includes(x.id)) ||
    /(?:authorization_snapshot|memory_snapshot|source_revisions)/i.test(text)
  )
    throw new ApiError("MODEL_UNAVAILABLE", 502);
  return text;
}
