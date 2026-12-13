import { moods } from "../../components/brand/dogcat";

export type BottleMood = keyof typeof moods;

export const BOTTLE_MOODS: BottleMood[] = Object.keys(moods) as BottleMood[];

const LEGACY_BOTTLE_MOOD_MAP: Record<string, BottleMood> = {
  疲惫: "有点累",
  迷茫: "纠结",
};

export function normalizeBottleMood(raw: string): BottleMood {
  if (raw in moods) return raw as BottleMood;
  return LEGACY_BOTTLE_MOOD_MAP[raw] ?? "平静";
}

export type WarmSeal = "拍拍肩" | "抱抱你" | "送片星光";

export const WARM_SEALS: { id: WarmSeal; label: string; hint: string }[] = [
  { id: "拍拍肩", label: "拍拍肩", hint: "轻轻拍了拍你的肩" },
  { id: "抱抱你", label: "抱抱你", hint: "隔着海风抱了抱你" },
  { id: "送片星光", label: "送片星光", hint: "寄来一小片温柔星光" },
];

export interface PlazaComment {
  id: string;
  authorId: string;
  authorName: string;
  authorAvatar: number;
  anonymous?: boolean;
  body: string;
  createdAt: number;
}

export interface PlazaPost {
  id: string;
  authorId: string;
  authorName: string;
  authorAvatar: number;
  anonymous?: boolean;
  body: string;
  createdAt: number;
  likes: number;
  likedByMe: boolean;
  comments: PlazaComment[];
}

export interface DriftBottle {
  id: string;
  mood: BottleMood;
  body: string;
  createdAt: number;
  /** 本人捞起的时间 */
  pickedAt?: number;
  /** 必须在 24 小时内回应的截止时间戳 */
  deadlineAt?: number;
  /** 附带的轻回应暖心贴印 */
  replySeal?: WarmSeal;
  /** 回应内容 */
  replyBody?: string;
  repliedAt?: number;
  /** 状态：漂流中 / 待我回应 / 已回应 / 已超时 */
  status: "floating" | "pending" | "replied" | "expired";
  /** 匿名标识 */
  alias: string;
}

export interface ThrownBottle {
  id: string;
  mood: BottleMood;
  body: string;
  createdAt: number;
  /** 是否已收到陌生旅人的回音 */
  echoReply?: {
    seal?: WarmSeal;
    body: string;
    repliedAt: number;
    alias: string;
    unread?: boolean;
  };
}

export interface PlazaStorage {
  posts: PlazaPost[];
  hiddenPostIds: string[];
  /** 海中待捞的匿名漂流瓶池 */
  seaPool: DriftBottle[];
  /** 当前已捞起、正等待 24 小时内回应的瓶子 */
  activeBottle: DriftBottle | null;
  /** 历史捞过的瓶子（已回应或已超时） */
  pickedHistory: DriftBottle[];
  /** 我匿名扔出去的瓶子 */
  thrownBottles: ThrownBottle[];
  /** 上一次成功捞瓶的日期 key（YYYY-MM-DD），每天限捞 1 次 */
  lastPickDate: string | null;
  /** 超过 24 小时未回应触发的 3 天冷静期截止时间戳 */
  cooldownUntil: number | null;
}

export const CURRENT_USER_ID = "me";
export const ONE_DAY_MS = 24 * 60 * 60 * 1000;
export const THREE_DAYS_MS = 3 * ONE_DAY_MS;
export const RELEASE_WINDOW_MS = 5 * 60 * 1000;

export function todayDateKey(now = Date.now()): string {
  const d = new Date(now);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function formatRelativeTime(ts: number, now = Date.now()): string {
  const diff = Math.max(0, now - ts);
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} 小时前`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days} 天前`;
  const d = new Date(ts);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

export function formatRemainingDuration(ms: number): string {
  if (ms <= 0) return "0 分钟";
  const totalMins = Math.max(1, Math.floor(ms / 60000));
  if (ms <= ONE_DAY_MS) {
    const hrs = Math.floor(totalMins / 60);
    const mins = totalMins % 60;
    if (hrs >= 24) return "24 小时";
    if (hrs > 0) return mins > 0 ? `${hrs} 小时 ${mins} 分` : `${hrs} 小时`;
    return `${mins} 分钟`;
  }
  const days = Math.floor(totalMins / (60 * 24));
  const hrs = Math.floor((totalMins % (60 * 24)) / 60);
  return hrs > 0 ? `${days} 天 ${hrs} 小时` : `${days} 天`;
}

export function buildInitialPlazaState(now = Date.now()): PlazaStorage {
  const h = (n: number) => now - n * 3600 * 1000;
  const m = (n: number) => now - n * 60 * 1000;

  return {
    posts: [
      {
        id: "post-1",
        authorId: "u-lin",
        authorName: "林间小橘",
        authorAvatar: 5,
        body: "下班顺路买了两支刚开一点点的洋甘菊，回到家把热水壶烧开的那一刻，突然觉得今天其实也没有那么累。",
        createdAt: m(24),
        likes: 14,
        likedByMe: false,
        comments: [
          {
            id: "c-101",
            authorId: "u-bai",
            authorName: "阿白",
            authorAvatar: 2,
            body: "洋甘菊配热茶真的很治愈，晚上可以早点钻被窝啦。",
            createdAt: m(12),
          },
          {
            id: "c-102",
            authorId: "u-qiu",
            authorName: "秋日慢车",
            authorAvatar: 6,
            body: "我也刚刚路过花店停了三分钟，秋冬的暖灯太让人安心了。",
            createdAt: m(6),
          },
        ],
      },
      {
        id: "post-2",
        authorId: CURRENT_USER_ID,
        authorName: "知间朋友",
        authorAvatar: 0,
        body: "这周尝试每天晚上把手机放远一点，留十五分钟翻几页旧书，睡前脑子安静了好多。大家最近有什么让自己慢下来的小习惯吗？",
        createdAt: h(3),
        likes: 9,
        likedByMe: true,
        comments: [
          {
            id: "c-201",
            authorId: "u-he",
            authorName: "禾风",
            authorAvatar: 1,
            body: "洗完澡把大灯关掉只留一盏暖黄小夜灯，仪式感拉满！",
            createdAt: h(2),
          },
        ],
      },
      {
        id: "post-3",
        authorId: "u-xing",
        authorName: "星海漫游",
        authorAvatar: 7,
        anonymous: true,
        body: "有时候并不是不想说话，只是需要一段不被催促的空白，等心里的水慢慢静下来再开口。祝刷到这条的人今晚都有好梦。",
        createdAt: h(6),
        likes: 23,
        likedByMe: false,
        comments: [
          {
            id: "c-301",
            authorId: "u-tao",
            authorName: "桃子汽水",
            authorAvatar: 3,
            body: "收下这份晚安，你也要好好照顾自己呀。",
            createdAt: h(5),
          },
        ],
      },
      {
        id: "post-4",
        authorId: "u-xia",
        authorName: "小夏",
        authorAvatar: 4,
        body: "和很亲近的人意见不一致时，你们会当场说完，还是各自冷静半天再好好聊？最近发现先写下来再发给对方，语气会温和好多。",
        createdAt: h(11),
        likes: 17,
        likedByMe: false,
        comments: [
          {
            id: "c-401",
            authorId: CURRENT_USER_ID,
            authorName: "知间朋友",
            authorAvatar: 0,
            body: "我会先说一句“我需要半小时整理一下想法，不是在冷战”，这样对方也安心。",
            createdAt: h(9),
          },
        ],
      },
    ],
    hiddenPostIds: [],
    seaPool: [
      {
        id: "bottle-sea-1",
        mood: "有点累",
        body: "连续加班了四天，刚才在地铁玻璃里看见自己的脸，忽然很想找个没人的海边发呆一下午。其实也没有发生什么大事，就是好想被轻轻拍拍肩膀说一句“已经很棒了”。",
        createdAt: h(2),
        status: "floating",
        alias: "潮汐来信 · 匿名旅人",
      },
      {
        id: "bottle-sea-2",
        mood: "想念",
        body: "路过以前常去的那家烤红薯摊，香味和三年前一模一样。虽然和老朋友不在同一座城市了，但还是默默希望他今年冬天穿得暖暖的。",
        createdAt: h(5),
        status: "floating",
        alias: "海风来信 · 匿名旅人",
      },
      {
        id: "bottle-sea-3",
        mood: "纠结",
        body: "年底看着大家都在做总结，突然有点慌，觉得自己这一年好像只是在努力把每天过完，没什么耀眼的成果。慢慢走也可以的吧？",
        createdAt: h(8),
        status: "floating",
        alias: "微光来信 · 匿名旅人",
      },
      {
        id: "bottle-sea-4",
        mood: "开心",
        body: "今天鼓起勇气和暗恋很久的人约了周末去看展，居然立刻答应了！不敢在朋友圈发，偷偷装进瓶子里分享给捞到它的陌生人，分你一半好运气。",
        createdAt: h(4),
        status: "floating",
        alias: "晴空来信 · 匿名旅人",
      },
    ],
    activeBottle: null,
    pickedHistory: [
      {
        id: "bottle-hist-1",
        mood: "平静",
        body: "雨下了一整个傍晚，在窗边听雨声写完了拖了半个月的计划，心情终于松了一口气。",
        createdAt: h(34),
        pickedAt: h(30),
        deadlineAt: h(6),
        replySeal: "拍拍肩",
        replyBody: "能把拖了很久的事收尾真的超级厉害，雨夜配轻松的心情最棒啦！",
        repliedAt: h(28),
        status: "replied",
        alias: "雨岸来信 · 匿名旅人",
      },
    ],
    thrownBottles: [
      {
        id: "thrown-1",
        mood: "平静",
        body: "希望下周的自己少一点内耗，把力气留给真正值得的人和事。",
        createdAt: h(26),
        echoReply: {
          seal: "送片星光",
          body: "一定会的！捞到这只瓶子的我也在替你加油，慢慢来不用着急。",
          repliedAt: h(2),
          alias: "路过的匿名旅人",
          unread: true,
        },
      },
    ],
    lastPickDate: null,
    cooldownUntil: null,
  };
}
