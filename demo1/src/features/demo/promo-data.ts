/**
 * 宣传演示（zhijian-promo）用的本地数据。
 *
 * 只在构建时注入 `VITE_PROMO=1` 时生效：写入 localStorage 的只是演示内容，
 * 刷新页面会重新写一遍，相当于回到初始状态；仓库内的 demo / e2e 不会执行到这里。
 */
export const promo = true;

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
    id: "11111111-1111-4111-8111-111111111106",
    kind: "todo",
    content: "顺路去花店带一把洋甘菊回来",
    due_at: "2026-11-09",
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-06T12:20:00.000Z",
    updated_at: "2026-11-06T12:20:00.000Z",
  },
  {
    id: "11111111-1111-4111-8111-111111111107",
    kind: "todo",
    content: "给厨房补充洗洁精和滤水壶滤芯",
    due_at: "2026-11-09",
    completed_at: "2026-11-09T09:30:00.000Z",
    ai_opt_in: false,
    created_at: "2026-11-06T12:40:00.000Z",
    updated_at: "2026-11-09T09:30:00.000Z",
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
    id: "11111111-1111-4111-8111-111111111108",
    kind: "todo",
    content: "把秋冬厚外套送去干洗店",
    due_at: "2026-11-15",
    completed_at: null,
    ai_opt_in: false,
    created_at: "2026-11-04T16:00:00.000Z",
    updated_at: "2026-11-04T16:00:00.000Z",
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
    status: "sent",
    kind: "message",
    created_at: "2026-11-03T11:30:00.000Z",
  },
  {
    id: "wish-demo-4",
    relationship_id: "garden",
    sender_id: "demo",
    recipient_id: "demo-peer",
    public_content: "周六下午一起去散步晒太阳吧？\n时间：2026-11-07\n地点：滨江公园",
    status: "accepted",
    kind: "invitation",
    created_at: "2026-11-02T14:20:00.000Z",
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
];

/** 空间建议：一条未读（出现在轮播里），一条已加入（出现在「空间建议」下）。 */
export const promoAdvice = [
  {
    id: "advice-demo-1",
    relationship_id: "garden",
    title: "这周留一个晚上，不谈安排",
    advice:
      "你们最近几次对话都围绕「谁做什么」。这周可以留一个晚上只聊感受：最近什么事让你累，什么事让你开心。不谈计划，也不急着解决。",
    is_read: false,
    accepted: false,
    created_at: "2026-11-07T12:00:00.000Z",
  },
  {
    id: "advice-demo-2",
    relationship_id: "garden",
    title: "对方忙碌时，先确认再帮忙",
    advice:
      "对方说「最近有点忙」时，先问一句「需要我做什么，还是先让你安静一会儿」。被问过再行动，比直接替对方安排更不容易被误解。",
    is_read: true,
    accepted: true,
    created_at: "2026-11-04T09:30:00.000Z",
  },
];

/** 共同记忆：空间里的相处模式，点进去能看到来源与确认状态。 */
export const promoSharedItems = [
  {
    id: "shared-demo-1",
    version: 2,
    content: "你们习惯把散步当作忙碌之后重新靠近彼此的方式。",
    type: "pattern",
    confirmation_state: "candidate",
    confirmed_by_me: false,
    updated_at: "2026-11-06T10:00:00.000Z",
    factual_basis: [
      {
        source_id: "demo-note-1",
        quote: "晚饭后一起去散步，慢慢聊今天的小事。",
      },
    ],
    source_refs: [
      { table: "relationship_wish_cards", id: "wish-demo-2", version: 1 },
    ],
  },
  {
    id: "shared-demo-2",
    version: 1,
    content: "对方忙的时候不追问，晚一点再聊，是你们默认的默契。",
    type: "pattern",
    confirmation_state: "confirmed",
    confirmed_by_me: true,
    updated_at: "2026-11-02T21:00:00.000Z",
    factual_basis: [
      {
        source_id: "demo-note-3",
        quote: "这周各自都很忙，说话变少了。想找个晚上一起吃顿饭。",
      },
    ],
    source_refs: [{ table: "private_notes", id: "demo-note-3", version: 1 }],
  },
  {
    id: "shared-demo-3",
    version: 1,
    content: "纪念日不必大费周章，一起做顿饭就算庆祝。",
    type: "pattern",
    confirmation_state: "candidate",
    confirmed_by_me: true,
    updated_at: "2026-10-28T19:20:00.000Z",
    factual_basis: [
      { source_id: "wish-demo-2", quote: "这周我来做饭，你早点回家就好。" },
    ],
    source_refs: [
      { table: "relationship_wish_cards", id: "wish-demo-2", version: 1 },
    ],
  },
];

/** 共同记忆的开关状态（演示里固定为双方都已允许）。 */
export const promoSharedState = {
  enabled: true,
  peer_enabled: true,
  member_count: 2,
  items: promoSharedItems,
};

export const promoAgreements = [
  {
    id: "agree-demo-1",
    title: "三个月内，一起决定要不要搬家",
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

/** 只在宣传演示里写入初始数据（若本地尚无记录时写入，保留用户在原型中的实时操作）。 */
export function seedPromoStorage() {
  if (!promo) return;
  try {
    if (!localStorage.getItem("between-demo-personal-items-v1")) {
      localStorage.setItem(
        "between-demo-personal-items-v1",
        JSON.stringify(promoItems),
      );
    }
    if (!localStorage.getItem("between-demo-personal-memory-v1")) {
      localStorage.setItem(
        "between-demo-personal-memory-v1",
        JSON.stringify(promoMemory),
      );
    }
    if (!localStorage.getItem("between-demo-wishes-v2")) {
      localStorage.setItem("between-demo-wishes-v2", JSON.stringify(promoWishes));
    }
  } catch {
    /* 隐私模式下写不进去就退回空演示 */
  }
}

export { day };

/** 私人助手的演示对话历史（进入页面就能看到几轮对话）。 */
export const promoChatHistory = [
  {
    id: "chat-demo-1",
    role: "user" as const,
    content: "这周我们因为家务吵了一次，我其实不太想再提，但又觉得憋着难受。",
  },
  {
    id: "chat-demo-2",
    role: "assistant" as const,
    content:
      "听起来你不是想赢一场争论，而是想让这件事真的过去。\n\n要不要先说说，那天最让你难受的是哪一句？不急着解决，先把那一刻说清楚。",
  },
  {
    id: "chat-demo-3",
    role: "user" as const,
    content: "他说「你总是这样」，我就突然不想说话了。",
  },
  {
    id: "chat-demo-4",
    role: "assistant" as const,
    content:
      "「你总是这样」把一次具体的事变成了对一个人的判断，难怪你会关上门。\n\n如果下次想换个说法，可以试试只讲这一次：「昨天我等你到十点，有点失落」。只描述发生的事，对方更容易接住，而不是先防守。",
  },
];