import { useEffect, useState } from "react";

/**
 * 文楷只服务信纸。把字体声明从全局样式里挪出来，按需加载，
 * 其余路由不再解析 104 KB 的 @font-face。
 */
let loaded = false;
let pending: Promise<unknown> | null = null;

export function loadLetterFont(): Promise<unknown> {
  pending ??= import("../../styles/foundation/fonts.css").then((mod) => {
    loaded = true;
    return mod;
  });
  return pending;
}

/** 字体样式到位前不渲染信纸，避免先出一版系统字体再跳变。 */
export function useLetterFontReady() {
  const [ready, setReady] = useState(loaded);
  useEffect(() => {
    let alive = true;
    void loadLetterFont().then(() => {
      if (alive) setReady(true);
    });
    return () => {
      alive = false;
    };
  }, []);
  return ready;
}
