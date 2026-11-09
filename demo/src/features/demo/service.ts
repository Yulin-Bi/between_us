import { dataSchema, noteInput, spaceInput, type Data } from "../../lib/domain";
/**
 * 宣传演示（独立副本 zhijian-promo）通过在构建时注入 `VITE_PROMO=1` 打开：
 * 带一份可浏览的种子内容，并且不写 localStorage（刷新即恢复）。
 * 仓库内的 demo / e2e 不设置该变量，保持原有的空种子与持久化行为。
 */
const promo = import.meta.env.VITE_PROMO === "1";
/** 仅作为历史键名保留。 */
export const storageKey = "between-demo-v1";
const spacesSeed: Data["spaces"] = [
  { id: "garden", name: "我们的小花园", type: "friend" },
  { id: "home", name: "一起好好生活", type: "roommate" },
];
const promoSeed: Data = {
  spaces: spacesSeed,
  notes: [
    {
      id: "demo-note-1",
      relationship_id: "garden",
      content:
        "今天下班路上看到桂花开了，突然想起去年秋天我们一起走过的那条路。",
      mood: "平静",
      created_at: "2026-11-02T20:10:00+08:00",
    },
    {
      id: "demo-note-2",
      relationship_id: "garden",
      content:
        "你记得我不吃香菜，点外卖的时候会帮我备注。这种小事让人很安心。",
      mood: "开心",
      created_at: "2026-11-01T12:40:00+08:00",
    },
    {
      id: "demo-note-3",
      relationship_id: "garden",
      content: "这周各自都很忙，说话变少了。想找个晚上一起吃顿饭。",
      mood: "想念",
      created_at: "2026-10-30T22:05:00+08:00",
    },
    {
      id: "demo-note-4",
      relationship_id: "garden",
      content:
        "周六一起把阳台收拾了一遍，摆上你买的那盆薄荷。晒着太阳喝茶的时候，觉得这间屋子终于像家了。",
      mood: "期待",
      created_at: "2026-10-27T16:30:00+08:00",
    },
    {
      id: "demo-note-5",
      relationship_id: "garden",
      content: "连着加了三天班，回家只想躺着。明天想早点睡。",
      mood: "有点累",
      created_at: "2026-10-24T23:20:00+08:00",
    },
    {
      id: "demo-note-6",
      relationship_id: "garden",
      content:
        "你说我最近总把「没事」挂在嘴边。想了想，好像确实在回避一些话题。",
      mood: "纠结",
      created_at: "2026-10-21T21:15:00+08:00",
    },
    {
      id: "demo-note-7",
      relationship_id: "home",
      content: "搬进来第一周，厨房还空着，但已经开始想象一起做饭的样子。",
      mood: "开心",
      created_at: "2026-10-18T19:40:00+08:00",
    },
  ],
  topics: [
    {
      id: "demo-topic-move",
      relationship_id: "garden",
      topic: "要不要一起搬到另一个城市生活？",
      status: "双方都在参与",
      brief:
        "我最近在认真考虑换一份工作。如果去杭州，我希望我们能一起过去；但我不想让你因为我的选择而勉强自己。",
      approved: true,
    },
    {
      id: "demo-topic-pottery",
      relationship_id: "garden",
      topic: "要不要一起报个周末的陶艺课？",
      status: "等待对方参与",
      brief: "",
      approved: false,
    },
    {
      id: "demo-topic-chores",
      relationship_id: "home",
      topic: "下个月的家务怎么分？",
      status: "等待对方参与",
      brief: "",
      approved: false,
    },
  ],
};
/** 仓库内的 demo：保持空内容，e2e 依赖这些空态。 */
const baseSeed: Data = { spaces: spacesSeed, notes: [], topics: [] };
/** 宣传演示：带可浏览的种子内容。 */
export const seed: Data = promo ? promoSeed : baseSeed;
export function loadDemo(): Data {
  if (promo) return dataSchema.parse(structuredClone(seed));
  try {
    return dataSchema.parse(
      JSON.parse(localStorage.getItem(storageKey) || JSON.stringify(seed)),
    );
  } catch {
    return structuredClone(seed);
  }
}
export function saveDemo(data: Data) {
  // 宣传演示只存在内存里：刷新即回到种子状态，不写任何存储。
  if (promo) return;
  localStorage.setItem(storageKey, JSON.stringify(dataSchema.parse(data)));
}
export function addSpace(data: Data, input: unknown): Data {
  return {
    ...data,
    spaces: [
      ...data.spaces,
      { ...spaceInput.parse(input), id: crypto.randomUUID() },
    ],
  };
}
export function saveNote(
  data: Data,
  spaceId: string,
  input: unknown,
  id?: string,
): Data {
  if (!data.spaces.some((s) => s.id === spaceId)) throw Error("空间不存在");
  const value = noteInput.parse(input);
  if (
    id &&
    !data.notes.some((n) => n.id === id && n.relationship_id === spaceId)
  )
    throw Error("记录不存在");
  return {
    ...data,
    notes: id
      ? data.notes.map((n) => (n.id === id ? { ...n, ...value } : n))
      : [
          {
            ...value,
            id: crypto.randomUUID(),
            relationship_id: spaceId,
            created_at: new Date().toISOString(),
          },
          ...data.notes,
        ],
  };
}
