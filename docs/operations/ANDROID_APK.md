# 知间 · Android APK 打包指南

更新：2026-12-11。本项目通过 **Capacitor 8** 将正式前端产物 `dist/` 打包进 Android WebView（本地 `https://localhost` 加载，JS/CSS/字体零网络延迟），后端统一连接 `https://db.zhijianapp.online` 与 `https://api.zhijianapp.online`。

## 当前配置一览

| 项目 | 值 |
| --- | --- |
| 配置文件 | [capacitor.config.ts](../../capacitor.config.ts) |
| 包名 (`appId`) | `com.zhijian.between.tokyo` |
| Web 资源目录 | `dist/`（仅包含正式前端，严禁打包 `demo/`） |
| 输出产物 | `apk/zhijian-zhijianapp-online-debug.apk`（Gradle 原始路径：`android/app/build/outputs/apk/debug/app-debug.apk`） |
| 最低版本 / 目标版本 | `minSdk 24`（Android 7.0+） / `targetSdk 36` |
| 环境来源 | 打包前由根目录 `.env.local` 注入 `VITE_SUPABASE_URL`、`VITE_SUPABASE_PUBLISHABLE_KEY`、`VITE_AGENT_SERVER_URL` |

## 打包前检查 `.env.local`

确认根目录 `.env.local` 指向正式域名（勿提交到 Git）：

```env
VITE_SUPABASE_URL=https://db.zhijianapp.online
VITE_SUPABASE_PUBLISHABLE_KEY=<你的 anon/publishable key>
VITE_AGENT_SERVER_URL=https://api.zhijianapp.online
VITE_PUBLIC_WEB_URL=https://zhijianapp.online
```

## 一键重新出包（Windows PowerShell）

Windows Defender 偶尔会锁定系统 `%TEMP%` 导致 esbuild 报 `Access is denied`，建议把临时目录指向 `.tmp-build/esbuild-tmp`：

```powershell
New-Item -ItemType Directory -Force "$PWD\.tmp-build\esbuild-tmp" | Out-Null
$env:TEMP = "$PWD\.tmp-build\esbuild-tmp"
$env:TMP = $env:TEMP

npm run build
npx cap sync android
node scripts/configure-android-links.mjs
Push-Location android; .\gradlew.bat assembleDebug; Pop-Location
Copy-Item -Force android/app/build/outputs/apk/debug/app-debug.apk apk/zhijian-zhijianapp-online-debug.apk
```

> 说明：直接执行 `npx cap sync android` 不会补齐深链配置，因此日常必须紧跟 `node scripts/configure-android-links.mjs`（或直接使用 `npm run android:apk`）。正式上架签名包使用 `npm run android:apk:release`。

## 安装到手机

- **直接安装**：将 `apk/zhijian-zhijianapp-online-debug.apk` 传到手机点击安装（允许安装未知来源应用）。
- **USB 调试覆盖安装**：

```powershell
adb install -r apk\zhijian-zhijianapp-online-debug.apk
```

- Debug 包与 Release 包签名不同，切换签名类型前需先卸载旧包。
