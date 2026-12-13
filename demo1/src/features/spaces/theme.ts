import { useSyncExternalStore } from "react";
import { useApp } from "../../app/provider";
import type { Space } from "../../lib/domain";
export const themes = {
  rose: "暖粉",
  blue: "雾蓝",
  sage: "浅绿",
  apricot: "暖杏",
} as const;
export type Theme = keyof typeof themes;
/**
 * 每种关系的默认配色。friend=sage、roommate=blue 与 v15 原型的两张关系卡一致，
 * 其余类型各用一套，避免所有空间看起来一样。
 */
const defaults: Record<Space["type"], Theme> = {
  couple: "rose",
  friend: "sage",
  roommate: "blue",
  family: "apricot",
  partner: "sage",
  custom: "apricot",
};
const subscribe = (callback: () => void) => {
  window.addEventListener("between-theme", callback);
  window.addEventListener("storage", callback);
  return () => {
    window.removeEventListener("between-theme", callback);
    window.removeEventListener("storage", callback);
  };
};
export function useRelationshipTheme(id: string, type: Space["type"]) {
  const { user } = useApp();
  const key = `between-theme:${user ?? "guest"}:${id}`;
  const fallback = defaults[type];
  const theme = useSyncExternalStore(
    subscribe,
    () => {
      try {
        const value = localStorage.getItem(key);
        return value && value in themes ? (value as Theme) : fallback;
      } catch {
        return fallback;
      }
    },
    () => fallback,
  );
  const setTheme = (value: Theme) => {
    try {
      localStorage.setItem(key, value);
      window.dispatchEvent(new Event("between-theme"));
      return true;
    } catch {
      return false;
    }
  };
  return { theme, setTheme };
}
