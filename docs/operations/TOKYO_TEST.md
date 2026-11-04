# 东京 Supabase 独立测试环境

> 文档整理注（2026-11-04）：本文保留原日期的观察、决策和验证状态，不代表当前部署状态。当前代码结构见[项目架构](../architecture/README.md)，全部文档见[文档导航](../README.md)。

更新日期：2026-10-23。

## 环境与隔离

- 测试副本：`C:\Users\kiralinn\OneDrive\Desktop\about us\between_project_tokyo_test`。
- 原项目：`between_project_new`，继续连接新加坡，业务代码及配置保持原状。
- 新加坡项目：`qvotcxrhtuptyzrrjsfj`，保留用于对比。
- 东京项目：`qhrhbklpuwbzllmbqpsk`，名称 `zhijian-tokyo-test`，区域 `ap-northeast-1`。
- 孟买旧项目：`attmcfvvcgbzqaaoidfp`，经用户确认已删除。账号的两个免费项目名额现在用于新加坡、东京。
- 副本包含原项目当前未提交的源码与 Android 工程，不包含原 Git 仓库、旧构建产物或旧 Supabase 关联缓存。依赖为独立副本，不使用链接指向原目录。

## 手机安装

APK：`apk/zhijian-0.1.0-tokyo-test-debug.apk`（9,379,120 字节）。

- 显示名称：**知间·东京测试**。
- 包名：`com.zhijian.between.tokyo`。
- 回调：`com.zhijian.between.tokyo://auth/callback`。
- 邀请链接：`com.zhijian.between.tokyo://join#...`。
- 与现有新加坡版可以并存；各自的登录、数据和邀请独立，不需要卸载原版。
- 未迁移旧账号和数据；在东京版重新注册。可以使用同一邮箱，两个项目的账号互不相通。

SHA256：`55153F2C9E4E9BC84C476257E9E26E969675151BAEB335338AA2F6387989B4D8`。

## 已配置

- 001–016 全部数据库迁移，包含 RLS、SQL RPC、资料原子同步和 520 字输入限制。
- 六个 Edge Functions：relationships、personal-agent、negotiation、privacy、wish-cards、review-worker。
- 六张表的 Realtime publication。
- 邮箱注册确认、8 位验证码、原中文邮件模板、发送频率限制。
- 腾讯企业邮箱 SMTP：SSL 465；沿用用户此前提供且认证成功的客户端专用密码，发件名称沿用“知间 APP”。
- 新加坡的 APP_ORIGIN、LLM_PROVIDER、DEEPSEEK_MODEL、DEEPSEEK_API_KEY 已逐项核对摘要一致，模型仍为 deepseek-flash。
- 东京独立 REVIEW_WORKER_SECRET，同步写入东京 Vault；每分钟 cron 调用东京 worker。
- 最近生活每 7 天、情绪回顾每 5 天，沿用当前连续回顾及无新增内容跳过逻辑。

注意：Supabase 认证配置接口返回的 SMTP 密码是不可直接复用的脱敏值；已用实际有效密码重新设置东京。没有改动新加坡 SMTP。

## 验收结果

- TypeScript/Vite 构建成功；Android assembleDebug 成功。
- 原有 native-links/auth-errors 测试：4/4 通过。
- APK 包名、启动 Activity、显示名称核对通过。
- 打包资源包含东京 URL，不包含新加坡 URL。
- 三个临时账号登录成功；连续三次资料修改及数据库昵称同步成功。
- 真实 Edge Functions：创建空间、生成邀请、接受邀请、发送并接受愿望卡成功。
- 第三人读取其他人的愿望卡返回空，RLS 隔离通过。
- 经认证的 Realtime 实测：B 收到 A 新建愿望卡的 INSERT 推送。
- 回顾权限设置读取成功，memo=7 天、emotion=5 天。
- 一次真实 DeepSeek 自动回顾生成并保存成功：done=1，failed=0。
- cron 最近执行 succeeded，worker 最近 HTTP 200。
- SMTP TLS 登录认证返回 235；未发送验收邮件，实际验证码送达需手机注册时检查。
- 所有临时测试账号、空间、回顾任务和记录已清理，用户数/空间数/回顾任务数归零。

本机 Node/Deno 直接请求遇到超时；真实接口验收改用 Windows 原生 HTTP/WebSocket 完成。以上是功能验证，不作为中国大陆手机网络的速度结论。

## 对比方法

1. 手机关闭代理，两版使用同一 Wi-Fi；再用同一移动数据网络各测一轮。
2. 分别检查登录、加载空间、保存昵称/头像、保存随记；每项重复几次，区分首次启动和后续操作。
3. 双人协作测试需要双方都安装东京版，并在东京版建立空间。
4. AI 响应还包含模型生成时间，不能单独代表数据库速度。
5. 两个测试环境都保留；用户确认东京更快后，再决定正式切换。

## 后续开发与切换

在本副本运行 `npm run dev`；构建使用 `npm run android:apk`。本机如遇 esbuild 系统临时目录权限错误，可将 TEMP/TMP 指向本副本的 `.tmp-build/temp` 后重试。

当前测试版的包名及链接特意添加 `.tokyo`。正式切换时，应保留原正式 App 的包名与链接约定，在原项目同步东京后端配置、重新构建并回归；不能直接把测试 APK 当作原 App 的覆盖更新包。

敏感临时导出已经清理；随机数据库密码仅保留在 `supabase/.temp/tokyo-db-password.dpapi`，由当前 Windows 用户的 DPAPI 加密保护。不要提交 `.env.local` 或 `supabase/.temp/`。
