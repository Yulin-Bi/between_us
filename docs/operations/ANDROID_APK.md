# 知间 · Android APK 打包指南

更新：2026-12-11。本项目通过 **Capacitor 8** 将正式前端产物 `dist/` 打包进 Android WebView（本地 `https://localhost` 加载，JS/CSS/字体零网络延迟），后端统一连接 `https://db.zhijianapp.online` 与 `https://api.zhijianapp.online`。

## 当前配置一览

| 项目 | 值 |
| --- | --- |
| 配置文件 | [capacitor.config.ts](../../capacitor.config.ts) |
| Release / Debug 包名 | `com.zhijian.between.tokyo` / `com.zhijian.between.tokyo.debug` |
| Web 资源目录 | `dist/`（仅包含正式前端，严禁打包 `demo1/`） |
| 输出产物 | `apk/zhijian-zhijianapp-online-debug.apk`（Gradle 原始路径：`android/app/build/outputs/apk/debug/app-debug.apk`） |
| 最低版本 / 目标版本 | `minSdk 24`（Android 7.0+） / `targetSdk 36` |
| 原生构建输入 | [签名与版本配置](../../android/app/build.gradle)、[Gradle Wrapper](../../android/gradle/wrapper/gradle-wrapper.properties)、[Manifest](../../android/app/src/main/AndroidManifest.xml) 和原生资源随源码提交 |
| 环境来源 | 打包前由根目录 `.env.local` 注入 `VITE_SUPABASE_URL`、`VITE_SUPABASE_PUBLISHABLE_KEY`、`VITE_AGENT_SERVER_URL` |

## 打包前检查 `.env.local`

确认根目录 `.env.local` 指向正式域名（勿提交到 Git）：

```env
VITE_SUPABASE_URL=https://db.zhijianapp.online
VITE_SUPABASE_PUBLISHABLE_KEY=<你的 anon/publishable key>
VITE_AGENT_SERVER_URL=https://api.zhijianapp.online
VITE_PUBLIC_WEB_URL=https://zhijianapp.online
```

## 从干净检出打包

安装项目使用的 Node.js 22、JDK 21、Android SDK Platform 36 和 SDK Build Tools。指定 `JAVA_HOME`、`ANDROID_HOME`，首次运行 `npm ci`。

Windows Defender 偶尔会锁定系统 `%TEMP%` 导致 esbuild 报 `Access is denied`，建议把临时目录指向 `.tmp-build/esbuild-tmp`：

```powershell
New-Item -ItemType Directory -Force "$PWD\.tmp-build\esbuild-tmp" | Out-Null
$env:TEMP = "$PWD\.tmp-build\esbuild-tmp"
$env:TMP = $env:TEMP

npm run android:apk
```

正式包使用 `npm run android:apk:release`，由发布员在本机配置 `android/keystore.properties`。`storeFile` 使用绝对路径或相对 `android/app` 的路径，其余字段为 `storePassword`、`keyAlias`、`keyPassword`。签名材料留在发布环境。两种构建均在复制前执行 `apksigner verify` 并打印证书指纹。

首次发版对照上一版 Release 的证书 SHA-256，确保签名一致，并把 `versionCode` 提升到上架版本之上。Debug 使用独立包名和深链 scheme，可与 Release 并存。需在目标环境的 Supabase Auth 允许 `com.zhijian.between.tokyo.debug://auth/callback` 后测试 Debug 邮件跳转。Release 继续使用 `com.zhijian.between.tokyo://auth/callback`。

## 安装到手机

- **直接安装**：将 `apk/zhijian-zhijianapp-online-debug.apk` 传到手机点击安装（允许安装未知来源应用）。
- **USB 调试覆盖安装**：

```powershell
adb install -r apk\zhijian-zhijianapp-online-debug.apk
```

- 新版 Debug 可与 Release 并存。旧版 Debug 曾使用 Release 包名，迁移前保留其本地数据，再按需卸载旧 Debug。
