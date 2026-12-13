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

export type PlazaTab = "all" | "mine";
export type PlazaSort = "latest" | "hot";
export const PLAZA_PAGE_SIZE = 20;
export const PLAZA_POST_MAX = 500;
export const PLAZA_COMMENT_MAX = 240;

export interface PlazaActivitySummary {
  unreadComments: number;
  unreadLikes: number;
  totalUnread: number;
  latestPostId: string | null;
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
  commentCount?: number;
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

export interface DriftSeaState {
  activeBottle: DriftBottle | null;
  pickedHistory: DriftBottle[];
  thrownBottles: ThrownBottle[];
  pickedHasMore?: boolean;
  thrownHasMore?: boolean;
  poolCount: number;
  lastPickDate: string | null;
  todayKey: string;
  cooldownUntil: number | null;
}

export const CURRENT_USER_ID = "me";
export const ONE_DAY_MS = 24 * 60 * 60 * 1000;
export const THREE_DAYS_MS = 3 * ONE_DAY_MS;
export const RELEASE_WINDOW_MS = 5 * 60 * 1000;

export function todayDateKey(now = Date.now()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(now));
  const y = parts.find((p) => p.type === "year")?.value ?? "2026";
  const m = parts.find((p) => p.type === "month")?.value ?? "01";
  const d = parts.find((p) => p.type === "day")?.value ?? "01";
  return `${y}-${m}-${d}`;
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
