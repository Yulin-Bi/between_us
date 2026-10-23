import { expect, it } from 'vitest';
import { recordContent } from '../lib/record-content';
import { dataSchema } from '../lib/domain';
import { generateContinuousReview } from '../../supabase/functions/_shared/review-context';

it('520 Unicode characters are accepted, longer new content rejected; stored long notes survive', () => {
  expect(recordContent.safeParse('😀'.repeat(520)).success).toBe(true);
  expect(recordContent.safeParse('字'.repeat(521)).success).toBe(false);
  const content = '旧'.repeat(4000);
  expect(dataSchema.parse({ spaces: [], topics: [], notes: [{ id:'old', relationship_id:'space', created_at:'2026-01-01', mood:'平静', content }] }).notes[0].content).toBe(content);
});

it('all records including long legacy content enter batches; previous review only enters the final synthesis', async () => {
  const records = Array.from({length:81}, (_,id) => ({id,content:String(id).padEnd(id===0?4000:520,'x')}));
  const calls: Record<string, unknown>[] = [];
  const previous = {summary:'previous'};
  const result = await generateContinuousReview({scope:'memo',records,previous_review:previous,period_start:'start',period_end:'end'}, {
    review:async value => {calls.push(value as Record<string,unknown>);return {title:'title',summary:'summary',advice:'advice'};},
  });
  expect(calls.filter(c=>c.stage==='partial_summary').flatMap(c=>c.records)).toEqual(records);
  expect(calls.slice(0,-1).every(c=>!c.previous_review)).toBe(true);
  expect(calls.at(-1)?.previous_review).toEqual(previous);
  expect(result?.summary).toBe('summary');
});

it('no new records means no repeated letter; partial model failure cannot publish a partial review', async () => {
  const context={scope:'memo',records:[],previous_review:{summary:'old'},period_start:'start',period_end:'end'};
  expect(await generateContinuousReview(context,{review:async()=>{throw Error('should not call');}})).toBeNull();
  await expect(generateContinuousReview({...context,records:Array.from({length:30},()=>({content:'x'.repeat(520)}))}, {review:async()=>{throw Error('model failed');}})).rejects.toThrow('model failed');
});
