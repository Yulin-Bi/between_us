# 知间 · Android APK 打包说明

本项目是 Vite + React 的网页 SPA（后端在 Supabase），通过 **Capacitor 8** 把 `dist/` 里的前端产物包进原生 Android 工程的 WebView，从而产出可安装的 APK。

## 当前工作区入口（2026-11-04）

当前 [Capacitor 配置](../../capacitor.config.ts) 使用 `appId=com.zhijian.between.tokyo`、`webDir=dist`。打包入口均使用正式前端，不包含独立 Demo：

```sh
npm run android:apk          # build → sync → 链接配置 → assembleDebug
npm run android:apk:release  # build → sync → 链接配置 → assembleRelease
```

正式后端地址来自根目录 `.env.local`。不要依据下方旧 APK 文件名或新加坡记录判断当前打包目标；应在打包前核对实际环境配置。产物和签名步骤沿用本机 Android 工程；源码配置不代表手机安装、邮件回跳、邀请或目标云项目已验收。

下文保留历次 APK、环境、命令与验证记录。旧包标识、新加坡地址、历史“最新包”和历史云端配置均以对应日期为限。当前架构见[架构 README](../architecture/README.md)，东京环境的既有记录见[东京测试记录](TOKYO_TEST.md)。

## 2026-10-22 新加坡与手机链接更新（历史配置）

- 新包：`apk/zhijian-0.1.0-singapore-links-debug.apk`，7,664,681 字节；SHA-256：`6FF59D5AFF41374B42F38BBEAAB43F702838926C819174409E9B3E8C026750C0`。旧命名 APK 保留，安装时请选新包。
- 不依赖生产网页域名。包内资源已核对只连接 `qvotcxrhtuptyzrrjsfj`（新加坡），未发现旧项目地址。5 个业务函数均实测允许 `https://localhost` 来源，APP_ORIGIN 已设为该来源。
- 保留邮箱确认；云端 Site URL 和允许回调均包含 `com.zhijian.between://auth/callback`。APK 注册明确指定此回调，邮件确认后唤起登录页，用户再用邮箱和密码登录。链接中的会话令牌不会自动导入登录态。旧邮件可能仍携带旧回调地址。
- APK 邀请改为 `com.zhijian.between://join#<token>`，接收者需要安装新版 App。聊天软件可能不把自定义 scheme 识别为可点击链接，尚未实现 HTTPS 网页中转。进入 App 后仍需登录并确认加入，链接本身不自动执行加入操作。
- 同时处理冷启动 `getLaunchUrl` 与运行中 `appUrlOpen`。`scripts/configure-android-links.mjs` 在 `android:sync` 后补齐 Manifest，避免被忽略的 android/ 重新生成时丢失配置。直接运行 `cap sync` 不会执行此脚本，日常请使用 npm 脚本。
- `android:apk` / `android:apk:release` 现在先 build，再 sync，再 Gradle，避免把旧 dist 打入新包。若 Windows 系统临时目录导致 esbuild Access denied，可把当前进程的 TEMP/TMP 指向项目 `.tmp-build` 再构建。
- 验证：typecheck、lint、3 项链接单测、Vite 构建及 Gradle assembleDebug 通过；已检查 APK 二进制 Manifest 的 auth/join 路由。没有连接实机，邮件客户端回跳、聊天软件邀请唤起仍需手机验收。云端回读已无声明配置差异；未声明的服务器设置保持不变。

手机验收：安装新包 → 注册新账号 → 在同一手机打开确认邮件 → 返回知间并输入密码登录。邀请需两台手机都安装新包。若浏览器阻止自动唤起，可在确认完成后手动返回 App 登录。

以下为初次打包的历史记录；旧“邀请链接失效 / 邮箱回跳未处理”说明已由本节替代。

---

## 1. 本次已完成的产物

| 项目 | 值 |
| --- | --- |
| APK 路径 | `apk/zhijian-0.1.0-debug.apk`（构建原始位置：`android/app/build/outputs/apk/debug/app-debug.apk`） |
| 大小 / SHA-256 | 7,366,531 字节 / `1B20733023387E948E5B647B611072600EE0B140055B77046D51DE2A8871F035` |
| 包名 / 版本 | `com.zhijian.between` / versionCode 1、versionName 0.1.0 |
| 应用名 / 图标 | 知间（已用品牌素材生成各密度图标与闪屏） |
| 编译参数 | compileSdk 36、targetSdk 36、minSdk 24（Android 7.0+） |
| 签名 | Android **Debug** 证书（`apk` 可直接安装，但不能上架） |
| 权限 | 仅 `android.permission.INTERNET` |

工具链版本：Capacitor 8.5.3 · Gradle 8.14.3 · AGP 8.13.0 · JDK 21（`D:\JAVA\JDK21`） · Node 22

本次为打包新增/改动的文件：

```
capacitor.config.ts                       Capacitor 配置（appId/appName/webDir/androidScheme）
android/                                  原生 Android 工程（由 npx cap add android 生成）
  local.properties                         指向本机 SDK（已加入 .gitignore）
  app/build.gradle                         applicationId / namespace = com.zhijian.between，versionName 0.1.0
  app/src/main/res/{mipmap-*,drawable*}/   品牌图标与闪屏（由 scripts/make-android-art.py 生成）
  gradle/wrapper/gradle-wrapper.properties distributionUrl 改为腾讯镜像（见 §7）
scripts/make-android-art.py               图标/闪屏生成脚本，换素材后重跑
package.json                              新增 android:add / android:sync / android:apk / android:apk:release / android:open
```

---

## 2. 平时改完代码，重新出包

```bash
npm run build          # 编译前端 → dist/（含 index.html，Capacitor 必需）
npx cap sync android   # 把 dist/ 拷进 android/app/src/main/assets/public
cd android && gradlew.bat assembleDebug
```

上面三条等价于一条：

```bash
npm run android:apk    # 产物：android/app/build/outputs/apk/debug/app-debug.apk
```

> `dist/` 里必须存在 `index.html`，否则 `cap sync` 会直接报错 —— 这是最常见的一次性坑。
> 只需改前端代码时，不必重跑 `cap add android`。

在 Android Studio 里打开原生工程（可选，便于调试与出正式包）：

```bash
npm run android:open
```

---

## 3. 装到手机上

方式一（USB 调试）：

```bash
C:\Users\kiralinn\AppData\Local\Android\Sdk\platform-tools\adb.exe install -r apk\zhijian-0.1.0-debug.apk
```

方式二：把 APK 拷进手机，点击安装（需在系统设置里允许「安装未知来源应用」）。

Debug 包与正式包签名不同，**不能覆盖安装**；先卸载旧包再装另一种。

---

## 4. 出正式包（签名 APK / 上架 AAB）

1）生成密钥库（**务必备份，丢了就无法再更新已上架应用**）：

```bash
keytool -genkeypair -v -keystore zhijian-release.keystore -alias zhijian ^
        -keyalg RSA -keysize 2048 -validity 10000
```

2）把签名配置加到 `android/app/build.gradle`（密码建议走环境变量，不要提交进 git）：

```groovy
android {
    signingConfigs {
        release {
            storeFile file(System.getenv("KS_FILE") ?: "../../zhijian-release.keystore")
            storePassword System.getenv("KS_PASS")
            keyAlias System.getenv("KS_ALIAS") ?: "zhijian"
            keyPassword System.getenv("KEY_PASS")
        }
    }
    buildTypes {
        release {
            signingConfig signingConfigs.release
            minifyEnabled false
            proguardFiles getDefaultProguardFile('proguard-android.txt'), 'proguard-rules.pro'
        }
    }
}
```

3）出包：

```bash
cd android
gradlew.bat assembleRelease   # → app/build/outputs/apk/release/app-release.apk（可分发安装）
gradlew.bat bundleRelease     # → app/build/outputs/bundle/release/app-release.aab（Google Play 上架格式）
```

每次上架前把 `android/app/build.gradle` 里的 `versionCode` 加 1、`versionName`（当前 0.1.0）同步更新。

---

## 5. 打包后的行为，与本项目相关的注意点

- **运行环境**：页面加载自 `https://localhost`（Capacitor 本地服务器 + `androidScheme: "https"`），属于安全上下文，`crypto.subtle`、`localStorage`、Supabase JS 均正常。
- **路由可用**：Capacitor 的本地服务器对「最后一段不含 `.`」的深路径会回退到 `index.html`（`html5mode` 默认开启），所以当前 `BrowserRouter`（`src/app/app.tsx`）在 APK 内刷新/深链是正常的，无需改 HashRouter。例外：路径最后一段带小数点时会返回 404。
- **仍需联网**：APK 里只有前端壳，数据全部走 Supabase。`.env.local` 的 `VITE_SUPABASE_URL` / `VITE_SUPABASE_PUBLISHABLE_KEY` 在构建时被内联进 JS —— publishable key 可以公开，但**绝不能**把 `service_role` key 放进 `VITE_*`。
- **邀请链接目前会失效（建议修）**：`src/features/spaces/invite.tsx:27` 用 `location.origin + "/join#" + token` 生成分享链接，在 APK 里 origin 是 `https://localhost`，分享给别人无法打开。建议改为固定线上域名：

  ```ts
  const WEB_BASE = import.meta.env.VITE_PUBLIC_WEB_URL ?? location.origin;
  setLink(`${WEB_BASE}/join#${result.token}`);
  ```

  并在 `.env.local` 加 `VITE_PUBLIC_WEB_URL=https://你的线上域名`。
- **邮箱确认 / 第三方登录**：若在 Supabase 打开邮箱确认或 OAuth，跳转回 App 需要自定义 scheme（`android/app/src/main/res/values/strings.xml` 里已有 `custom_url_scheme=com.zhijian.between`）：给 `AndroidManifest.xml` 的 `<activity>` 加 `VIEW`/`BROWSABLE` 的 `<intent-filter>`，再用 `@capacitor/app` 的 `appUrlOpen` 事件导航（`@capacitor/app` 已安装，见下一条），同时把该 scheme 加进 Supabase Auth 的 Redirect URLs。当前只做邮箱密码登录，可暂不处理。
- **Android 返回手势**：Capacitor 8 核心不再处理系统返回键，由 `@capacitor/app`（v8.1.2）插件接管。`src/components/app-shell.tsx` 的 Layout 里注册了 `backButton` 监听：优先关闭打开中的 `<dialog>`（派发 `cancel` 事件让组件自行收尾）；三个主界面（`/spaces`、`/memo`、`/settings`）视为顶层，返回直接 `exitApp()` 回桌面；更深层级的页面按路由历史后退（`history.state.idx > 0`）。仅原生环境生效，浏览器不注册。
- **换图标/闪屏**：替换 `public/assets/brand/logo/` 素材后运行 `python scripts/make-android-art.py`，再重新打包。
- **改包名**：改 `capacitor.config.ts` 的 `appId` 后需要重跑 `npx cap add android`（或手改 `android/app/build.gradle` 的 `namespace`/`applicationId` 与 `MainActivity` 的 package）。应用显示名改 `strings.xml` 的 `app_name`。

---

## 6. 环境前提（新机器上重装时）

- JDK 21，并设置 `JAVA_HOME`（本机为 `D:\JAVA\JDK21`）。
- Android SDK：`platforms;android-36`、build-tools（AGP 8.13 默认 35.0.0）、`platform-tools`。SDK 路径写在 `android/local.properties` 的 `sdk.dir`。
- Node ≥ 22（Capacitor 8 要求）。
- 依赖下载量：Gradle 发行包 + AGP + AndroidX ≈ 300 MB 以上，首次构建约 4 分钟。

---

## 7. 本机特有的坑（本次已绕过）

1. **Gradle 发行包域名超时**：`services.gradle.org` 及其 302 目标在本机不可达（wrapper 默认只等 10 秒）。已把
   `android/gradle/wrapper/gradle-wrapper.properties` 的 `distributionUrl` 指向
   `https://mirrors.cloud.tencent.com/gradle/gradle-8.14.3-all.zip`，并把 `networkTimeout` 提到 120000。
   网络正常时可改回 `https\://services.gradle.org/distributions/gradle-8.14.3-all.zip`。
2. **SDK 目录原先只有安装占位文件**：`platforms/android-36.1`、`build-tools/36.1.0`、`37.0.0` 里都只有一个 `.installer`（无效）。缺少的 `platforms;android-36`、`build-tools;35.0.0`、`platform-tools` 已由 AGP 自动补装完成。
3. **工程位于 OneDrive 同步目录**：`android/app/build`、`android/.gradle` 会被同步，构建会变慢、偶发文件锁。建议把工程移出 OneDrive，或用 `--project-cache-dir`/`buildDir` 把中间产物指到本地磁盘。
4. **`.gitignore`**：目前整个 `android/` 被忽略（本次由你手动调整），加上 `apk/`、`dist/`、`.npm-cache`、`.cap-inspect`、`.tmp-build`。若希望原生工程入库（CI 出包需要），把 `.gitignore` 里的 `android` 一行换成 §1 中列出的具体生成物路径即可。

---

## 8. 本次执行的完整命令序列（可复现）

```powershell
npm install --save @capacitor/core @capacitor/android --cache "$PWD\.npm-cache"
npm install --save-dev @capacitor/cli --cache "$PWD\.npm-cache"
# 写 capacitor.config.ts
npm run build                     # 生成 dist/（必须有 index.html）
npx cap add android               # 生成 android/ 并把 appId/appName 写入
npx cap sync android              # dist/ → android/app/src/main/assets/public
python scripts/make-android-art.py  # 品牌图标 + 闪屏

$env:JAVA_HOME="D:\JAVA\JDK21"
$env:ANDROID_HOME="C:\Users\kiralinn\AppData\Local\Android\Sdk"
$env:ANDROID_SDK_ROOT=$env:ANDROID_HOME
.\android\gradlew.bat -p android assembleDebug     # BUILD SUCCESSFUL in 3m 49s
```

## 2026-10-25 知间 1.0.0 正式版

- 安装包：`apk/zhijian-1.0.0-release.apk`，9,740,989 字节；SHA-256：`35E2587E7822303620D6AA0FC184D5F41A47A0AF853AD1112A6E91AD3B7A6A37`。证书 SHA-256：`b2a206a48d810dc49369d3006a4c34d9bced2d02896ba92180d69be3bd594b0e`。
- 版本 versionCode 2 / versionName 1.0.0；应用名改为「知间」（原「知间·东京测试」，strings.xml 与 capacitor.config.ts 同步修改，避免 cap sync 刷回）。appId 保持 `com.zhijian.between.tokyo`。
- 桌面图标与闪屏换为 Logo Kit 奶油底吉祥物（用户指定 `04_Previews/mark_on_cream.jpg` 观感）。素材拷入 `public/assets/brand/logo/app-icon-cream-1024.png` 与 `zhijian-mascot-mark.png`，`scripts/make-android-art.py` 已指向新素材并将底色采样改为四角取众数（结果 #FAF8F1）。
- 正式签名：`android/zhijian-release.keystore`（alias `zhijian`，RSA 2048，有效期 10000 天），凭据在 `android/keystore.properties`。两者都在 android/ 下，不入库。**keystore 丢失 = 已装用户永远无法覆盖更新，务必备份到项目外（网盘/U盘）。**
- `android/app/build.gradle`：release 读取 `android/keystore.properties` 签名；文件缺失时回退为未签名构建（不影响无密钥的机器）。出包命令不变：`npm run android:apk:release`。
- 验证：aapt 确认 versionName 1.0.0 / label 知间；apksigner 确认正式证书（CN=zhijian）；APK 内 192px 启动图标与全部密度闪屏均为新奶油底素材。

## 2026-10-22 资料保存与注册提示修复包

安装包：`apk/zhijian-0.1.0-auth-profile-fix-debug.apk`（本轮最新，包含之前的新加坡和手机链接处理）。配套 016 迁移已部署新加坡，头像/昵称与对方可见昵称改为数据库同事务同步；移除客户端额外 upsert。

注册不再自动重发；邮件额度、频率、邮箱确认及网络错误分别提示，并加入刷新仍有效的短时冷却。注册冷却不影响登录。默认 SMTP 限制保持，用户决定本轮暂不配置自定义 SMTP。详见 [原因与验证](../implementation/AUTH_PROFILE_FIX.md)。
