import type { LetterStampKind } from "../../components/brand/letter-stamp";
import type { LetterMood } from "../../components/brand/letter-sheet";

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
};

const READ_STORAGE_KEY = "zhijian-read-notices-v1";

/**
 * 官方通知与版本动态列表：
 * 新增一条不同 id 的通知即可自动点亮「我的」页紧凑通知横幅的未读圆点。
 */
export const appNotices: readonly AppNotice[] = [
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
