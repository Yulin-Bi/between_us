# 知间 · Android APK 打包指南

2026 年 12 月 14 日更新。**Capacitor 8** 将正式前端 `dist/` 打包进 Android WebView，以 `https://localhost` 加载本地资源。业务请求连接 `https://db.zhijianapp.online` 与 `https://api.zhijianapp.online`。

## 当前配置一览

| 项目 | 值 |
| --- | --- |
| 配置文件 | [capacitor.config.ts](../../capacitor.config.ts) |
| Release / Debug 包名 | `com.zhijian.between.tokyo` / `com.zhijian.between.tokyo.debug` |
| Web 资源目录 | `dist/`（仅包含正式前端，严禁打包 `demo1/`） |
| 调试包输出位置 | `apk/current/debug/zhijian-debug.apk` 和同目录 `manifest.json` |
| 发布包输出位置 | `apk/current/release/zhijian-release.apk` 和同目录 `manifest.json` |
| 最低版本 / 目标版本 | `minSdk 24`（Android 7.0+） / `targetSdk 36` |
| 原生构建输入 | [签名与版本配置](../../android/app/build.gradle)、[Gradle Wrapper](../../android/gradle/wrapper/gradle-wrapper.properties)、[Manifest](../../android/app/src/main/AndroidManifest.xml) 和原生资源随源码提交 |
| 环境来源 | 打包前由根目录 `.env.local` 注入下方四项公开配置 |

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
if ($LASTEXITCODE -ne 0) { throw '打包失败，请勿分发已有文件。' }
```

正式包使用 `npm run android:apk:release`，由发布员在本机配置 `android/keystore.properties`。`storeFile` 使用绝对路径或相对 `android/app` 的路径，其余字段为 `storePassword`、`keyAlias`、`keyPassword`。签名材料留在发布环境。两种构建均在复制前执行 `apksigner verify` 并打印证书指纹。

首次发版对照上一版 Release 的证书 SHA-256，确保签名一致，并把 `versionCode` 提升到上架版本之上。Debug 使用独立包名和深链 scheme，可与 Release 并存。需在目标环境的 Supabase Auth 允许 `com.zhijian.between.tokyo.debug://auth/callback` 后测试 Debug 邮件跳转。Release 继续使用 `com.zhijian.between.tokyo://auth/callback`。

## 校验并安装到手机

**网页与 APK 分开发版。** 主站改为 DNS 直连不改变 APK 内置的前端。2026-12-14 的 121、124 版发布未同步重打 APK。现有 `apk/current/` 只表示相应构建类型上次成功的产物。分发前用目标提交重建，核对 `manifest.json` 的 `builtAt`、`webEntry`、`versionCode` 与 `sha256`，另记本次 Git 提交。101 版清单只适用于当时的包。

本阶段只分发本轮成功打包的 `apk/current/<variant>/` 文件。脚本校验签名、包名、构建类型和网页入口，复制并核对 SHA-256 后更新同目录清单。清单记录构建时间、版本、入口与当前摘要。请核对终端本轮打印的摘要并留作发布记录。根目录 `apk/*.apk` 及其他旧副本仅供历史对照，部分仍调用已下线接口，不用于安装或分发。切换构建类型时须用对应 npm 脚本重建，避免把另一种类型的深链配置带入安装包。

在项目根目录执行以下 PowerShell 命令。设备需已连接并开启 USB 调试。

```powershell
$dir = 'apk/current/debug'
$meta = Get-Content -Raw -LiteralPath "$dir/manifest.json" -ErrorAction Stop | ConvertFrom-Json
$file = "$dir/zhijian-debug.apk"
$actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256 -ErrorAction Stop).Hash
if ($meta.applicationId -ne 'com.zhijian.between.tokyo.debug' -or
    $meta.variant -ne 'debug' -or $meta.file -ne 'zhijian-debug.apk' -or
    $actual -ne $meta.sha256) { throw '当前包与清单不一致，请重新打包。' }
Write-Output "SHA-256 $actual"
adb install -r $file
if ($LASTEXITCODE -ne 0) { throw '安装失败。' }
```

## 设备验收

- 先核对构建版本和后端兼容性。协商共识只读，心意卡约定仍可由双方分别确认。用两个账号核对私密笔记隔离、撤权、未读状态、空间首页预览和重新连接后的实时更新。浏览器测试不能替代 Android 真机验收。
- 用测试账号检查归档画像、会话列表和广场分页。加载多页再切回前台，确认保留原位置且可以主动从头刷新。
- 分别从手输码页面和邀请 A 打开邀请 B。与发送方核对链接核对码。A 的延迟回包不得把 B 页面带回旧空间。
- 用虚构内容验证私人资料导出。系统文件选择器取消、存储失败和写入成功须有不同反馈。成功后重新打开 JSON 核对中文、表情和条目数。Web 端仅提示已发起下载。
- 在断网及请求未完成时，确认首登问卷可仅本次关闭。APK 内置静态资源，未保存的业务写入仍需联网后核对，不能依赖自动补发。
