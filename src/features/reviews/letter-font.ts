import { useEffect, useState } from "react";

/**
 * 文楷只服务信纸。把字体声明从全局样式里挪出来，按需加载，
 * 其余路由不再解析 104 KB 的 @font-face。
 */
let loaded = false;
let pending: Promise<boolean> | null = null;
let fontImporter: () => Promise<unknown> = () =>
  import("../../styles/foundation/fonts.css");

/** 超过该时间字体样式仍未就绪，则先用系统字体展开信纸（fonts.css 已配 font-display: swap）。 */
export const LETTER_FONT_FALLBACK_MS = 450;

export function loadLetterFont(): Promise<boolean> {
  if (loaded) return Promise.resolve(true);
  pending ??= fontImporter().then(
    () => {
      loaded = true;
      return true;
    },
    () => {
      // 加载失败（如发版后旧 tab 哈希失效或弱网）时清理 pending，避免永久卡死。
      pending = null;
      return false;
    },
  );
  return pending;
}

/**
 * 等待字体就绪，但在失败或超过 fallbackMs 后立即 resolve，
 * 保证信件与说明页绝不会永久停在「正在展开信纸」。
 */
export function waitForLetterFontReady(
  fallbackMs = LETTER_FONT_FALLBACK_MS,
): Promise<boolean> {
  if (loaded) return Promise.resolve(true);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      globalThis.clearTimeout(timer);
      resolve(ok);
    };
    const timer = globalThis.setTimeout(() => finish(false), fallbackMs);
    void loadLetterFont().then(finish);
  });
}

/** 字体样式到位前短暂等待；失败或超时后立即放行，绝不永久停在「正在展开信纸」。 */
export function useLetterFontReady(fallbackMs = LETTER_FONT_FALLBACK_MS) {
  const [ready, setReady] = useState(loaded);
  useEffect(() => {
    if (loaded) {
      setReady(true);
      return;
    }
    let alive = true;
    void waitForLetterFontReady(fallbackMs).then(() => {
      if (alive) setReady(true);
    });
    return () => {
      alive = false;
    };
  }, [fallbackMs]);
  return ready;
}

/** 仅供单元测试重置内部状态。 */
export function _resetLetterFontForTest(importer?: () => Promise<unknown>) {
  loaded = false;
  pending = null;
  fontImporter = importer ?? (() => import("../../styles/foundation/fonts.css"));
}
