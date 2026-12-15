import { moods } from "../../components/brand/dogcat";

export type BottleMood = keyof typeof moods;

export const BOTTLE_MOODS: BottleMood[] = Object.keys(moods) as BottleMood[];

export type WarmSeal = "拍拍肩" | "抱抱你" | "送片星光";

export const WARM_SEALS: { id: WarmSeal; label: string; hint: string }[] = [
  { id: "拍拍肩", label: "拍拍肩", hint: "轻轻拍了拍你的肩" },
  { id: "抱抱你", label: "抱抱你", hint: "隔着海风抱了抱你" },
  { id: "送片星光", label: "送片星光", hint: "寄来一小片温柔星光" },
];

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
  commentCount: number;
  cursorAt: string;
  score: number;
}

export interface DriftBottle {
  id: string;
  mood: BottleMood;
  body: string;
  createdAt: number;
  /** 仅待回应的瓶子携带本次拾取编号。 */
  pickId?: string;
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

export function pickupKey(owner: string | null, bottle: DriftBottle | null) {
  return owner && bottle?.pickId ? [owner, bottle.id, bottle.pickId].join("/") : "";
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
  unreadEchoCount: number;
  latestEcho: { id: string; body: string } | null;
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

const BEIJING_DATE_FMT = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "numeric",
  day: "numeric",
});

function beijingDateParts(ms: number) {
  const parts = BEIJING_DATE_FMT.formatToParts(new Date(ms));
  return {
    y: Number(parts.find((p) => p.type === "year")?.value ?? 2026),
    m: Number(parts.find((p) => p.type === "month")?.value ?? 1),
    d: Number(parts.find((p) => p.type === "day")?.value ?? 1),
  };
}

/** 广场与回声海统一纯日期格式：今年 `12月15日`，跨年 `2025年12月15日`（北京时间）。 */
export function formatPlazaDate(ts: number, now = Date.now()): string {
  const target = beijingDateParts(ts);
  const current = beijingDateParts(now);
  return target.y === current.y
    ? `${target.m}月${target.d}日`
    : `${target.y}年${target.m}月${target.d}日`;
}

export const formatRelativeTime = formatPlazaDate;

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
