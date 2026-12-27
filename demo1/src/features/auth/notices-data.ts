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

const READ_STORAGE_KEY = "between-demo1-read-notices-v1";

/**
 * 远程/热更新公告列表结构：
 * 后续上线只需将此静态数组替换为后端 `/api/notices` 或静态 JSON 拉取，
 * 新增一条新 `id` 的通知即可自动点亮「我的」页紧凑通知卡的未读圆点。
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
      "当前服务运行在中国香港独立节点，功能与界面仍在持续打磨中；若偶尔遇到维护或细节不够顺手，给你带来不便非常抱歉。",
    ],
    email: "biyulin@njust.edu.cn",
    emailOutro: "如果你有功能反馈或想法，欢迎写信给",
    meta: "知间官方公告 · 持续更新",
    signature: "你的狗猫",
    mood: "自豪",
    stampKind: "welcome",
  },
  {
    id: "notice-stationery-update-2026-12",
    tag: "更新",
    eyebrow: "近期小记",
    bannerText: "近期优化了信纸排版、个人记忆与夜间阅读体验",
    title: "更静谧的信纸，陪你读完每一段日常",
    date: "2026-12-10",
    paragraphs: [
      "这段时间我们重新打磨了回顾信纸的纸感与行距，希望你在翻开「最近生活」和「情绪回顾」时，能像拆开一封真正寄来的纸质小信。",
      "同时我们也统一了个人记忆、空间记忆与个人资料页面的交互节奏，后续的版本更新与维护提醒都会第一时间送到这里。",
    ],
    meta: "版本动态 · 体验打磨",
    signature: "你的狗猫",
    mood: "平静",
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
