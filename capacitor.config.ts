import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.zhijian.between.tokyo",
  appName: "知间",
  webDir: "dist",
  // 打包进 APK 的网页资源由本机 WebView 通过 https://localhost 提供，
  // 这样 Supabase 的 secure cookie / crypto.subtle 等 API 才能正常使用。
  android: {
    allowMixedContent: false,
    // Capacitor logs plugin arguments by default in debug builds.
    loggingBehavior: "none",
    webContentsDebuggingEnabled: false,
  },
  ios: {
    contentInset: "never",
    allowsLinkPreview: false,
    scrollEnabled: true,
    preferredContentMode: "mobile",
  },
  server: {
    androidScheme: "https",
  },
};

export default config;
