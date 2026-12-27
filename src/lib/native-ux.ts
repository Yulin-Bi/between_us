import { Capacitor } from "@capacitor/core";
import { StatusBar, Style } from "@capacitor/status-bar";
import { Haptics, ImpactStyle } from "@capacitor/haptics";

export type AppearanceTheme = "light" | "dark";

const STATUS_BAR_BG: Record<AppearanceTheme, string> = {
  light: "#f8f7f2",
  dark: "#11161f",
};

/**
 * Syncs native Android/iOS status bar icon contrast and background tint
 * whenever the user switches appearance or the OS dark mode changes.
 * Strictly a no-op on web browsers.
 */
export async function syncNativeStatusBar(theme: AppearanceTheme): Promise<void> {
  if (!Capacitor.isNativePlatform()) return;
  try {
    await StatusBar.setStyle({
      // In Capacitor StatusBar: Style.Dark renders light icons for dark backgrounds;
      // Style.Light renders dark icons for light backgrounds.
      style: theme === "dark" ? Style.Dark : Style.Light,
    });
  } catch {
    /* ignore unsupported platform */
  }
  try {
    await StatusBar.setBackgroundColor({ color: STATUS_BAR_BG[theme] });
  } catch {
    /* ignore edge-to-edge / iOS */
  }
}

/** Light tactile tap feedback for primary confirmations (todo check, bottle pick/throw). */
export function hapticLight(): void {
  if (!Capacitor.isNativePlatform()) return;
  void Haptics.impact({ style: ImpactStyle.Light }).catch(() => {});
}

/** Subtle selection tick for lightweight toggles (Plaza resonate, pull-to-refresh threshold). */
export function hapticSelection(): void {
  if (!Capacitor.isNativePlatform()) return;
  void Haptics.selectionChanged().catch(() => {});
}

/**
 * Creates a monotonic foreground-sync throttle gate so quick tab switches
 * don't spam network refetches, while returning after >= `minIntervalMs`
 * immediately triggers a fresh sync.
 */
export function createForegroundThrottle(minIntervalMs = 15_000) {
  let lastSyncAt = 0;
  return {
    shouldSync(now: number = Date.now()): boolean {
      if (now - lastSyncAt < minIntervalMs) return false;
      lastSyncAt = now;
      return true;
    },
    markSynced(now: number = Date.now()): void {
      lastSyncAt = now;
    },
  };
}

/** Deterministic 6-char support code derived from an Error (safe to display in production). */
export function formatErrorCode(error: Error | null | undefined): string {
  const seed = `${error?.name ?? "Error"}:${(error?.message ?? "").slice(0, 80)}`;
  let hash = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    hash ^= seed.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return "ZJ-" + ((hash >>> 0) % 16777216).toString(36).toUpperCase().padStart(5, "0");
}
