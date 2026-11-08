/**
 * 宣传演示（zhijian-promo）用的本地数据。
 *
 * 只在构建时注入 `VITE_PROMO=1` 时生效：写入 localStorage 的只是演示内容，
 * 刷新页面会重新写一遍，相当于回到初始状态；仓库内的 demo / e2e 不会执行到这里。
 */
export const promo = import.meta.env.VITE_PROMO === "1";

const now = "2026-11-08T09:00:00.000Z";
const day = (iso: string) => iso.slice(0, 10);

export const promoItems = [
  {
    id: "11111111-1111-4111-8111-111111111101",
    kind: "memo",
    content:
      "周五下班前把周报发出去，顺手把下周三的评审约上。",
    due_at: null,
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-07T10:20:00.000Z",
    updated_at: "2026-11-07T10:20:00.000Z",
  },
  {
    id: "11111111-1111-4111-8111-111111111102",
    kind: "todo",
    content: "把阳台那盆薄荷换个大一点的盆",
    due_at: "2026-11-09",
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-06T12:00:00.000Z",
    updated_at: "2026-11-06T12:00:00.000Z",
  },
  {
    id: "11111111-1111-4111-8111-111111111103",
    kind: "memo",
    content:
      "最近总在通勤路上想事情，准备把想到的随手记下来，周末再整理一次。",
    due_at: null,
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-05T08:40:00.000Z",
    updated_at: "2026-11-05T08:40:00.000Z",
  },
  {
    id: "11111111-1111-4111-8111-111111111104",
    kind: "todo",
    content: "预约一次体检，把去年没做的项目补上",
    due_at: "2026-11-15",
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-04T15:10:00.000Z",
    updated_at: "2026-11-04T15:10:00.000Z",
  },
  {
    id: "11111111-1111-4111-8111-111111111105",
    kind: "memo",
    content: "想把每周三晚上空出来，不安排任何事。",
    due_at: null,
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-02T21:05:00.000Z",
    updated_at: "2026-11-02T21:05:00.000Z",
  },
];

export const promoMemory = {
  version: 3,
  onboarding_status: "completed",
  analysis_enabled: true,
  paused: false,
  entries: [
    {
      id: "22222222-2222-4222-8222-222222222201",
      field: "care",
      value: "先陪着我就好，不用急着给建议",
      version: 1,
      suppressed: false,
    },
    {
      id: "22222222-2222-4222-8222-222222222202",
      field: "conflict",
      value: "先冷静一下，再回来聊",
      version: 1,
      suppressed: false,
    },
    {
      id: "22222222-2222-4222-8222-222222222203",
      field: "tone",
      value: "温和一点，给我鼓励",
      version: 1,
      suppressed: false,
    },
    {
      id: "22222222-2222-4222-8222-222222222204",
      field: "avoid",
      value: "替我下结论",
      version: 1,
      suppressed: false,
    },
    {
      id: "22222222-2222-4222-8222-222222222205",
      field: "focus",
      value: "照顾好自己现在的状态，把节奏慢下来",
      version: 1,
      suppressed: false,
    },
  ],
  memories: [
    {
      id: "33333333-3333-4333-8333-333333333301",
      content: "你在连续忙碌之后，更容易在晚上写长一点的记录。",
      type: "pattern",
      version: 1,
      relationship_id: null,
      confirmation_state: "candidate",
      lifecycle_state: "active",
      updated_at: now,
      source_kind: "inferred",
      factual_basis: [
        {
          source_id: "demo-note-5",
          quote: "连着加了三天班，回家只想躺着。明天想早点睡。",
        },
      ],
    },
    {
      id: "33333333-3333-4333-8333-333333333302",
      content: "散步和做饭，是你重新靠近重要的人的方式。",
      type: "pattern",
      version: 1,
      relationship_id: null,
      confirmation_state: "candidate",
      lifecycle_state: "active",
      updated_at: now,
      source_kind: "inferred",
      factual_basis: [
        {
          source_id: "demo-note-1",
          quote: "今天下班路上看到桂花开了，突然想起去年秋天我们一起走过的那条路。",
        },
      ],
    },
  ],
};

export const promoWishes = [
  {
    id: "wish-demo-1",
    relationship_id: "garden",
    sender_id: "demo-peer",
    recipient_id: "demo",
    public_content: "谢谢你昨天耐心听我说话。周末一起走走吧，随便逛逛也行。",
    status: "sent",
    kind: "message",
    created_at: "2026-11-06T13:00:00.000Z",
  },
  {
    id: "wish-demo-2",
    relationship_id: "garden",
    sender_id: "demo",
    recipient_id: "demo-peer",
    public_content: "这周我来做饭，你早点回家就好。",
    status: "accepted",
    kind: "message",
    created_at: "2026-11-03T11:30:00.000Z",
  },
  {
    id: "wish-demo-3",
    relationship_id: "garden",
    sender_id: "demo-peer",
    recipient_id: "demo",
    public_content: "下周日一起去看那个展？票我已经先看好了。",
    status: "sent",
    kind: "invitation",
    created_at: "2026-11-01T09:15:00.000Z",
  },
];

export const promoReviews = [
  {
    id: "44444444-4444-4444-8444-444444444401",
    scope: "memo" as const,
    title: "这一周，你把节奏放慢了一点",
    summary:
      "这周你写下的多是「想把节奏慢下来」：少安排一些事，把周三晚上空出来，也认真记下了想做的事。忙碌的时候，你仍在给自己留出口。",
    advice:
      "下周可以只挑一件真正想推进的事，其余的先放在备忘里。想慢下来的时候，不必用完成更多来证明自己在前进。",
    source_count: 7,
    period_start: "2026-11-02",
    period_end: "2026-11-08",
    created_at: "2026-11-08T08:00:00.000Z",
  },
  {
    id: "44444444-4444-4444-8444-444444444402",
    scope: "emotion" as const,
    title: "累的时候，你更想被陪着",
    summary:
      "这周的情绪记录里，「有点累」出现了两次。你写下想早点睡，也写下想找人一起吃顿饭——比起建议，你更需要有人在旁边。",
    advice:
      "如果愿意，可以把「一起吃顿饭」真的约出来。表达需求不是添麻烦，对你们来说，它常常是重新靠近的开始。",
    source_count: 4,
    period_start: "2026-10-26",
    period_end: "2026-11-01",
    created_at: "2026-11-01T08:00:00.000Z",
  },
  {
    id: "44444444-4444-4444-8444-444444444403",
    scope: "memo" as const,
    title: "你开始把想法写具体了",
    summary:
      "从「最近有点乱」到写下具体的时间、地点和要做的事，你的记录变得更清楚，也更容易在之后接上。",
    advice: "继续保持这样的写法：具体的时间点，会帮你在之后更容易开始。",
    source_count: 5,
    period_start: "2026-10-19",
    period_end: "2026-10-25",
    created_at: "2026-10-25T08:00:00.000Z",
  },
];

export const promoAgreements = [
  {
    id: "agree-demo-1",
    title: "周六上午，一起去菜市场",
    origin: "negotiation" as const,
    mine: false,
    done: false,
    peer: false,
  },
  {
    id: "agree-demo-2",
    title: "这周我来做饭",
    origin: "card" as const,
    mine: true,
    done: false,
    peer: true,
  },
  {
    id: "agree-demo-3",
    title: "下周日一起去看展",
    origin: "card" as const,
    mine: false,
    done: true,
    peer: true,
  },
];

/** 只在宣传演示里写入初始数据。 */
export function seedPromoStorage() {
  if (!promo) return;
  try {
    localStorage.setItem(
      "between-demo-personal-items-v1",
      JSON.stringify(promoItems),
    );
    localStorage.setItem(
      "between-demo-personal-memory-v1",
      JSON.stringify(promoMemory),
    );
    localStorage.setItem("between-demo-wishes-v1", JSON.stringify(promoWishes));
  } catch {
    /* 隐私模式下写不进去就退回空演示 */
  }
}

export { day };
