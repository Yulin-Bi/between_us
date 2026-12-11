# 知间 · 系统架构

更新：2026-12-11。描述当前正式版（`zhijianapp.online` 与 Android APK）的完整前后端架构、隐私边界与后台任务粒度。

## 总体拓扑

```mermaid
flowchart TD
  Web[正式网页 zhijianapp.online] --> CF[Cloudflare Free CDN]
  CF --> Caddy[zhijian-caddy TLS + SPA]
  APK[Capacitor Android APK] --> Caddy
  Caddy --> WebStatic[静态前端 /srv/web]
  Web & APK -->|直连 api.zhijianapp.online| CaddyAPI[Caddy 反向代理 SSE]
  Web & APK -->|直连 db.zhijianapp.online| CaddyDB[Caddy 反向代理 Kong]
  CaddyAPI --> Agent[zhijian-agent-server openJiuwen 0.1.22]
  CaddyDB --> Kong[zhijian-sb-kong API 网关]
  Kong --> Auth[zhijian-sb-auth GoTrue v2.170.0]
  Kong --> Rest[zhijian-sb-rest PostgREST]
  Kong --> RT[supabase-realtime WebSocket]
  Auth & Rest & RT --> PG[(zhijian-sb-db PostgreSQL 15 + pgvector)]
  Agent -->|Docker 内网直连 <1ms| Kong
  Agent -->|asyncpg + pgvector HNSW| PG
  Agent --> LLM[deepseek-flash + 阿里云百炼 text-embedding-v3]
  Auth -->|SMTP SSL 465| Exmail[腾讯企业邮]
  Auth -->|Docker 内网 :8090| MailTpl[Caddy 邮件模板静态服务]
  Demo[独立 Demo demo/src/] --> Local[浏览器本地存储]
```

所有核心服务均已 **100% 独立部署**在香港轻量应用服务器（2C4G）的 7 个 Docker 容器中，不再依赖海外托管 Supabase 或任何 Supabase Edge Functions。

## 目录职责

```text
between_project_tokyo/
├── src/                         # 正式前端（React 19 + TypeScript + Vite 7）
│   ├── main.tsx                 # 应用入口与 QueryClient 缓存策略
│   ├── app/                     # 路由（含次级路由懒加载）、Auth Guard、Provider
│   ├── features/                # 按业务划分的页面、服务与单测
│   ├── components/              # App Shell、CalendarSheet 日历、UI 与 Mango 品牌组件
│   ├── lib/                     # Supabase 客户端、agent-server 客户端、北京时间分组工具
│   ├── styles/                  # foundation / components / features 分层样式
│   └── test/                    # Vitest + PGlite 单元与数据库语义测试
├── agent-server/                # Python 3.12 + openJiuwen 0.1.22 智能体与业务后端
│   ├── app/agents/              # 私人助手、客观调解、周期回顾、自进化建议、Mango 关怀
│   ├── app/memory/              # 双域记忆、跨源提炼、PGVectorBaseVectorStore
│   ├── app/rails/               # PrivacyFirewallRail 隐私防泄漏护栏
│   ├── app/workers/             # 后台自治调度器（记忆/向量/回顾/建议/关怀/到期注销）
│   └── Caddyfile                # 生产环境 Caddy 路由与缓存配置
├── infra/supabase-selfhost/     # 精简 5 容器自建 Supabase 编排、备份脚本与 6 位 OTP 邮件模板
├── supabase/migrations/         # PostgreSQL 结构、RLS、RPC 迁移链（现行 70 条，详见目录清单）
├── demo/                        # 独立本地演示应用（与正式前端构建期强隔离）
├── openjiuwen-assets/           # 开源社区资产包（Expert/Plugin/Skill 与上游 PR 说明）
├── scripts/                     # 文档校验、Android 深链配置、数据库测试脚本
└── docs/                        # 现行架构与运维文档
```

## 正式前端

- **路由与拆包**：[vite.config.ts](../../vite.config.ts) 将 `react / supabase / react-query / zod / icons` 拆分为长期 `immutable` 缓存的独立 vendor chunk，[src/app/app.tsx](../../src/app/app.tsx) 对次级路由采用 `React.lazy` 按需加载；[index.html](../../index.html) 内联日间/夜间主题感知启动过渡屏，避免弱网刷新白屏。
- **信纸字体韧性**：[letter-font.ts](../../src/features/reviews/letter-font.ts) 按需加载霞鹜文楷 Lite（`font-display: swap`），内置失败清理与 `450ms` 超时兜底，确保信件与开发阶段说明页绝不卡死在「正在展开信纸」。
- **缓存与分页**：
  - [src/main.tsx](../../src/main.tsx) 全局 `QueryClient` 默认 `staleTime: 120s`、`gcTime: 15min`、`refetchOnWindowFocus: false`；资料、空间、成员、回顾、日历、权限等低频数据使用 `3–10 分钟` 缓存并配合写入精确失效 / Realtime 推送，清理无意义高频轮询。
  - 个人记忆（[memory/service.ts](../../src/features/memory/service.ts)）与来源记录（[source-records.tsx](../../src/features/memory/source-records.tsx)）严格保持 `staleTime: 0, gcTime: 0` 隐私边界，登出时调用 `queryClient.clear()`。
  - 情绪海、心意卡、聊天、个人备忘均采用游标分页与北京时间按日分组（[date-groups.ts](../../src/lib/date-groups.ts)），共用 [CalendarSheet](../../src/components/calendar-picker.tsx) 按日期筛选。

## 后端服务与业务路由

### 1. `agent-server`（`api.zhijianapp.online`）

基于 `FastAPI` + `openjiuwen==0.1.22`，同时承接智能体能力与全部原 Edge Functions 业务路由：

| 路由前缀 | 职责 | 底层能力 |
| --- | --- | --- |
| `/health` | 健康检查与引擎状态自检 | 配置状态、openJiuwen 版本 |
| `/v1/personal-agent` | 空间私人助手（SSE 流式 + `requestId` 协议） | `ReActAgent` + `ContextEngine` + 按需工具 `recall_my_memories` |
| `/v1/negotiation` | 一起决定（私人草稿 → 授权摘要 → 共同提案） | `Workflow(neutral-privacy-mediator)` + `PrivacyFirewallRail` |
| `/v1/relationships` | 创建/加入空间、邀请管理 | 用户 JWT + 受检 RPC |
| `/v1/wish-cards` | 心意卡发送、回复、接受、撤回、删除 | 用户 JWT + 受检 RPC |
| `/v1/advice/feedback` & `/v1/advice/playbook` | 关系建议用户反馈与自进化规则读取 | `ContextEvolver(ACEMemory)` |
| `/v1/workers/run` | 管理员密钥受保护的后台周期手动触发入口 | 校验 `X-Worker-Secret` |

### 2. 自建精简 Supabase（`db.zhijianapp.online`）

位于 [infra/supabase-selfhost](../../infra/supabase-selfhost/README.md)，包含 `postgres:15.8 + pgvector`、`gotrue:v2.170.0`、`postgrest:v12.2.8`、`realtime:v2.34.47`、`kong:2.8.1` 五个容器：
- 注册与重置密码采用 **6 位邮箱验证码（OTP）**，由腾讯企业邮通过 SSL 465 发送，自定义 Mango 中文 HTML 模板由 Caddy 内部 `:8090` 端口向 GoTrue 提供。
- 全部业务表启用 RLS，核心动作与跨成员可见性由数据库 RPC 与隐私账本强制约束。

## 后台任务与大模型 API 粒度

后台调度器由 [background.py](../../agent-server/app/workers/background.py) 统一驱动（每 60 分钟心跳一次，各项任务具备严格门禁，绝不空跑烧额度）：

| 任务 | 触发粒度与门禁 | 说明 |
| --- | --- | --- |
| **跨来源个人记忆提炼** | 默认每 **72 小时（3 天）**一次；仅在**北京时间 00:30–08:30**（DeepSeek 谷价时段）运行；要求至少 **3 条**新动态且累计 **≥60 字** | 已消费动态推进水位，不重复消耗旧内容 |
| **pgvector 向量同步** | 增量同步确认态记忆、同事务触发器零延迟清理撤权/归档/遗忘向量 | 仅对新增/变更记录调用 Embedding（阿里云百炼 `text-embedding-v3`，1024 维） |
| **周期生活/情绪回顾** | 最近生活每 **7 天**、情绪回顾每 **5 天**（北京时间 08:00 排期）；周期内无新增/更新记录直接 `skipped` | 两类回顾独立授权，互不触发 |
| **关系建议生成** | 由关系建议任务队列触发，经 `ACEMemory` 偏好演化 + `PrivacyFirewallRail` 零原文泄露审计后发布 | 绝不把一方私人原文直接透传给对方 |
| **Mango 主动关怀** | 不按小时轮询；仅在北京时间 **11:00 / 20:00** 温和窗口评估，**24h 评估冷却 + 72h 卡片冷却** + 高信号 SQL 门禁 | 避免过度打扰与无效模型调用 |
| **到期注销清理** | 每轮扫描超过 7 天冷静期的注销申请 | 幂等匿名化 `auth.users` 并清理业务数据 |

## 测试与验证边界

| 命令 | 覆盖范围 |
| --- | --- |
| `npm run check` | TypeScript 类型检查、ESLint、Markdown 链接检查、Vitest（29 文件 / 310 用例）、生产构建 |
| `npm run check:docs` | 检查仓库内所有现行 Markdown 本地链接 |
| `pytest agent-server/tests` | `agent-server` 单元测试（路由、隐私护栏、记忆、工作流、后台任务门禁） |
| `npm run test:e2e` / `npm run test:styles` | 独立 Demo 交互测试 / 正式前端样式回归 |
| `npm run android:apk` | 构建正式前端 → Capacitor 同步 → 深链配置 → Gradle Debug APK |
