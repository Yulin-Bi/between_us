import { useQuery } from "@tanstack/react-query";
import type { LetterStampKind } from "../../components/brand/letter-stamp";
import type { LetterMood } from "../../components/brand/letter-sheet";
import { supabase } from "../../lib/client";

/**
 * Current bundled client version used to compare against server `app_notices.min_app_version`.
 * Bump whenever a new Android APK build is published.
 */
export const APP_CLIENT_VERSION = "0.2.0";

export function compareSemver(a: string, b: string): number {
  const pa = a.split(".").map((n) => Number.parseInt(n, 10) || 0);
  const pb = b.split(".").map((n) => Number.parseInt(n, 10) || 0);
  const len = Math.max(pa.length, pb.length, 3);
  for (let i = 0; i < len; i++) {
    const diff = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (diff !== 0) return diff > 0 ? 1 : -1;
  }
  return 0;
}

export type AppNotice = {
  id: string;
  tag: string;
  eyebrow: string;
  bannerText: string;
  title: string;
  date: string;
  paragraphs: readonly string[];
  email?: string;
  emailOutro?: string;
  meta: string;
  signature: string;
  mood: LetterMood;
  stampKind: LetterStampKind;
  minAppVersion?: string;
  downloadUrl?: string;
};

const READ_STORAGE_KEY = "zhijian-read-notices-v1";

/**
 * 官方通知与版本动态列表：
 * 新增一条不同 id 的通知即可自动点亮「我的」页紧凑通知横幅的未读圆点。
 */
export const appNotices: readonly AppNotice[] = [
  {
    id: "notice-apk-download-2026-12",
    tag: "客户端",
    eyebrow: "多端体验",
    bannerText: "Android 客户端 APK 开放直接下载，支持手机与电脑多端互通",
    title: "知间支持网页版与 Android 客户端多端体验啦",
    date: "2026-12-27",
    paragraphs: [
      "现在无论使用电脑浏览器、手机浏览器直接访问 zhijianapp.online，还是在 Android 手机安装独立客户端 APK，都可以登录同一个账号顺畅体验知间，随记、待办、长期记忆与双人协商实时同步。",
      "如需在 Android 手机本地安装，点击下方「下载 APK」按钮即可直接获取官方签名安装包（下载完成后在系统安装提示中允许安装即可）。",
    ],
    email: "biyulin@njust.edu.cn",
    emailOutro: "如果在使用网页版或 Android 客户端时有任何建议，欢迎写信给",
    meta: "知间官方公告 · 多端互通",
    signature: "你的狗猫",
    mood: "自豪",
    stampKind: "welcome",
    downloadUrl: "https://zhijianapp.online/downloads/zhijian-android.apk",
  },
  {
    id: "notice-dev-stage-2026-12",
    tag: "通知",
    eyebrow: "来自知间",
    bannerText: "知间开发阶段说明与反馈渠道",
    title: "谢谢你陪知间慢慢长大",
    date: "2026-12-13",
    paragraphs: [
      "知间目前还处于开发阶段，功能与体验都会不断完善和优化。",
      "知间已部署在独立香港服务器（zhijianapp.online），你的私人记录与长期记忆均由你自主授权与管理，并支持随时导出或注销；若偶尔遇到维护或细节不够顺手，给你带来不便非常抱歉。",
    ],
    email: "biyulin@njust.edu.cn",
    emailOutro: "如果你有功能反馈或想法，欢迎写信给",
    meta: "知间官方公告 · 持续更新",
    signature: "你的狗猫",
    mood: "自豪",
    stampKind: "welcome",
  },
  {
    id: "notice-plaza-launch-2026-12",
    tag: "更新",
    eyebrow: "版本更新",
    bannerText: "上线「广场与回声海」及全新蜡笔绘本视觉体验",
    title: "广场、回声海与更静谧的新界面上线啦",
    date: "2026-12-13",
    paragraphs: [
      "我们带来了全新的「广场」与「回声海」匿名漂流瓶，你可以随时分享日常小事，或每天捞起一只来自远方的匿名瓶子，在 24 小时内送出一句温暖回音。",
      "同时我们也打磨了全新的回顾信纸、三类头像库、统一夜间柔和蓝夜主题以及个人与空间记忆的卡片交互，后续版本动态也会持续送到这里。",
    ],
    meta: "版本动态 · 体验打磨",
    signature: "你的狗猫",
    mood: "自豪",
    stampKind: "note",
  },
];

function readSeenIds(): Set<string> {
  try {
    const raw = JSON.parse(localStorage.getItem(READ_STORAGE_KEY) ?? "[]");
    if (Array.isArray(raw)) {
      return new Set(raw.filter((v): v is string => typeof v === "string"));
    }
  } catch {
    /* ignore */
  }
  return new Set();
}

export function isNoticeUnread(id: string): boolean {
  return !readSeenIds().has(id);
}

export function markNoticeRead(id: string): void {
  try {
    const next = readSeenIds();
    next.add(id);
    localStorage.setItem(READ_STORAGE_KEY, JSON.stringify([...next]));
  } catch {
    /* ignore */
  }
}

const VALID_STAMPS = new Set<LetterStampKind>([
  "welcome",
  "life",
  "emotion",
  "invitation",
  "note",
]);

function mapRemoteNotice(row: Record<string, unknown>): AppNotice | null {
  const id = typeof row.id === "string" ? row.id : "";
  const title = typeof row.title === "string" ? row.title : "";
  const bannerText = typeof row.banner_text === "string" ? row.banner_text : "";
  const date = typeof row.notice_date === "string" ? row.notice_date : "";
  if (!id || !title || !bannerText || !date) return null;
  const paragraphs = Array.isArray(row.paragraphs)
    ? row.paragraphs.filter((p): p is string => typeof p === "string" && p.trim().length > 0)
    : [];
  const rawStamp = typeof row.stamp_kind === "string" ? row.stamp_kind : "welcome";
  const stampKind: LetterStampKind = VALID_STAMPS.has(rawStamp as LetterStampKind)
    ? (rawStamp as LetterStampKind)
    : "welcome";
  return {
    id,
    tag: typeof row.tag === "string" && row.tag ? row.tag : "通知",
    eyebrow: typeof row.eyebrow === "string" && row.eyebrow ? row.eyebrow : "来自知间",
    bannerText,
    title,
    date,
    paragraphs,
    email: typeof row.email === "string" && row.email ? row.email : undefined,
    emailOutro:
      typeof row.email_outro === "string" && row.email_outro
        ? row.email_outro
        : undefined,
    meta:
      typeof row.meta === "string" && row.meta
        ? row.meta
        : "知间官方公告 · 持续更新",
    signature:
      typeof row.signature === "string" && row.signature
        ? row.signature
        : "你的狗猫",
    mood: "自豪",
    stampKind,
    minAppVersion:
      typeof row.min_app_version === "string" && row.min_app_version.trim()
        ? row.min_app_version.trim()
        : undefined,
    downloadUrl:
      typeof row.download_url === "string" && row.download_url.trim()
        ? row.download_url.trim()
        : undefined,
  };
}

/**
 * Fetches active server-driven notices from `public.app_notices` with instant
 * fallback to bundled `appNotices` when offline or unconfigured.
 */
export function useAppNotices(): readonly AppNotice[] {
  const query = useQuery({
    queryKey: ["app-notices"],
    staleTime: 10 * 60_000,
    retry: 1,
    placeholderData: appNotices,
    queryFn: async (): Promise<readonly AppNotice[]> => {
      if (!supabase) return appNotices;
      const { data, error } = await supabase
        .from("app_notices")
        .select(
          "id,tag,eyebrow,banner_text,title,notice_date,paragraphs,email,email_outro,meta,signature,mood,stamp_kind,min_app_version,download_url,priority",
        )
        .order("priority", { ascending: false })
        .order("created_at", { ascending: false })
        .limit(20);
      if (error || !data || data.length === 0) return appNotices;
      const mapped = data
        .map((row) => mapRemoteNotice(row as Record<string, unknown>))
        .filter((item): item is AppNotice => item !== null);
      return mapped.length > 0 ? mapped : appNotices;
    },
  });
  return query.data ?? appNotices;
}

export function isUpdateNoticeRequired(notice: AppNotice): boolean {
  return (
    !!notice.minAppVersion &&
    compareSemver(APP_CLIENT_VERSION, notice.minAppVersion) < 0
  );
}
