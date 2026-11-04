# 项目架构

更新：2026-11-04。依据当前工作区的路由、服务层、函数入口、调度 SQL、迁移和构建配置整理。本文描述源码结构；目标环境是否已应用某条迁移、部署某个函数或配置模型，需要单独验证。

## 应用与后端边界

```mermaid
flowchart TD
  Web[正式网页] --> App[React 正式应用 src/]
  Android[Capacitor Android] --> App
  App --> Client[Supabase 用户客户端]
  Client --> DB[PostgreSQL / RLS / 受检 RPC]
  Client --> API[业务 Edge Functions]
  API --> Model[服务端模型 Provider]
  API --> DB
  Cron[pg_cron + pg_net] --> Worker[review-worker / memory-worker]
  Worker --> Model
  Worker --> DB
  Demo[独立 Demo demo/src/] --> Local[浏览器本地数据]
```

正式前端负责交互与展示。用户登录、行级数据权限、业务动作校验和派生产物提交由后端约束；模型密钥只在 Edge Functions 中使用。Demo 没有通向正式后端的调用链。

## 目录职责

```text
between_project_tokyo/
├── src/
│   ├── main.tsx                 # 正式入口、QueryClient、样式入口
│   ├── app/                     # BrowserRouter、登录 Guard、Provider
│   ├── features/                # 按业务划分的页面与服务
│   ├── components/              # 布局、确认弹窗、页面基础组件、UI、品牌
│   ├── lib/                     # 用户客户端、API、模型上下文的前端类型与适配
│   ├── styles/                  # foundation / components / features
│   └── test/                    # 单元、权限、数据库语义与边界测试
├── demo/                        # 独立 HTML、入口、源码、样式、Vite 配置
├── public/                      # 共用静态资源
├── supabase/
│   ├── functions/               # 业务端点与共享模型/记忆/建议模块
│   ├── migrations/              # 数据库结构、RLS、RPC 的迁移链
│   ├── setup/                   # review / memory 调度安装 SQL
│   ├── seed/                    # 按需手动测试数据，不进入迁移链
│   └── tests/                   # 数据库测试边界说明
├── e2e*/                        # 分环境的浏览器测试与正式样式基准
├── scripts/                     # 验证、打包配置、文档检查等工具
├── docs/                        # 文档唯一入口
└── android/ / apk/ / dist/       # 本地工程或构建产物，Git 忽略
```

根目录 [README](../../README.md) 提供启动与常用命令；[文档导航](../README.md) 区分现行说明与历史记录。

## 正式前端

入口为 [src/main.tsx](../../src/main.tsx)，路由集中在 [app/app.tsx](../../src/app/app.tsx)。[Provider](../../src/app/provider.tsx) 维护登录恢复、用户与退出操作，不持有演示业务数据。React Query 管理服务端查询缓存和刷新。

| 业务目录 | 主要职责与路由 |
| --- | --- |
| [auth](../../src/features/auth) | 登录、注册、找回密码、资料、隐私与 AI 设置；`/welcome`、`/settings/*` |
| [spaces](../../src/features/spaces) | 空间列表、空间首页、成员、邀请与空间设置；`/spaces`、`/spaces/:id` |
| [memo](../../src/features/memo) | 个人随记与待办；`/memo`、`/memo/new`、`/memo/edit/:itemId` |
| [notes](../../src/features/notes) | 私人情绪记录；`/spaces/:id/emotions`，保留 `/spaces/:id/notes` 旧路由入口 |
| [cards](../../src/features/cards) | 心里话、小邀请、回复和共同约定；`/spaces/:id/cards`、`/spaces/:id/tasks` |
| [assistant](../../src/features/assistant) | 空间私人助手、历史会话、流式消息与请求恢复；`/spaces/:id/assistant` |
| [negotiation](../../src/features/negotiation) | 发起协商、私人草稿、授权摘要、共同提案与版本；`/spaces/:id/negotiations`、`/negotiations/:id` |
| [memory](../../src/features/memory) | 偏好、画像、归档、来源、共同模式与授权；`/settings/memory/*` |
| [reviews](../../src/features/reviews) | 生活与情绪回顾、日历；`/settings/reviews/:scope`、`/settings/calendar` |
| [insights](../../src/features/insights) | 关系建议、单一建议开关与反馈，嵌入空间页面 |

业务页面与服务放在所属 `features/`。跨页面的 `PageIntro`、`FeatureRow` 等组件放在 [page-primitives.tsx](../../src/components/page-primitives.tsx)，通用确认交互使用 [confirmation.tsx](../../src/components/confirmation.tsx)。不要复制页面或重新加入 `cloud.tsx`/Demo 两套正式路由。

数据访问集中使用 [client.ts](../../src/lib/client.ts) 和 [api.ts](../../src/lib/api.ts)。普通读取与受检 RPC 通过 Supabase 用户客户端执行，业务 Edge Function 通过 `invoke` 调用；页面不创建自己的 service role 客户端。

样式只从 [styles/index.css](../../src/styles/index.css) 进入：基础变量与排版放 `foundation/`，共享控件放 `components/`，业务规则放 `features/`。维护约定见[样式 README](../../src/styles/README.md)，不再按版本增加覆盖文件。

## 独立 Demo 与 Android

Demo 使用 [demo/index.html](../../demo/index.html)、[demo/src/main.tsx](../../demo/src/main.tsx) 和 [demo/vite.config.ts](../../demo/vite.config.ts)。它拥有自己的 Provider、本地存储、页面和样式，不读取根目录环境文件，不创建云客户端。正式与 Demo 仅共享依赖安装和 `public/`，不能互相导入业务源码。

| 应用 | 开发命令 | 构建产物 |
| --- | --- | --- |
| 正式前端 | `npm run dev` | `npm run build` → `dist/` |
| Demo | `npm run dev:demo` | `npm run build:demo` → `demo/dist/` |

两份 Vite 配置在构建时检查模块边界，单元测试也检查相对导入与 Demo SDK 引用。详细规则见 [Demo README](../../demo/README.md)。

[Capacitor 配置](../../capacitor.config.ts) 的 `webDir` 为正式 `dist`，当前源码 appId 为 `com.zhijian.between.tokyo`。Android 脚本先构建正式前端，再同步工程和链接配置，最后执行 Gradle；不会打入 Demo。生成的 `android/` 与 `apk/` 是本机产物，不是独立的业务代码实现。

## 服务端入口与模型调用

当前有七个实际的 `index.ts` 函数入口，配置见 [supabase/config.toml](../../supabase/config.toml)。

| 函数 | 职责 | 调用身份 |
| --- | --- | --- |
| [relationships](../../supabase/functions/relationships/index.ts) | 创建空间、邀请与成员相关动作 | 用户 JWT |
| [wish-cards](../../supabase/functions/wish-cards/index.ts) | 卡片、回复、接受与撤回 | 用户 JWT |
| [negotiation](../../supabase/functions/negotiation/index.ts) | 协商动作与模型生成 | 用户 JWT |
| [personal-agent](../../supabase/functions/personal-agent/index.ts) | 私人助手请求协议和 SSE | 用户 JWT |
| [privacy](../../supabase/functions/privacy/index.ts) | 导出、清理与注销相关动作 | 用户 JWT |
| [review-worker](../../supabase/functions/review-worker/index.ts) | 周期回顾、统一关系建议批处理、注销与治理清理 | 独立 worker 密钥 |
| [memory-worker](../../supabase/functions/memory-worker/index.ts) | 每日推断整理、确定性事实索引与治理清理 | 独立 worker 密钥 |

`review-worker` 和 `memory-worker` 不依赖网关用户 JWT 授权，分别在函数内校验 `x-review-secret` 与 `x-memory-secret`。关闭这两个入口的网关 JWT 检查不表示允许匿名执行任务。

[_shared/llm.ts](../../supabase/functions/_shared/llm.ts) 封装模型 Provider；[_shared/memory](../../supabase/functions/_shared/memory) 管理受检上下文、输入组装、输出合同和抽取；[_shared/advice](../../supabase/functions/_shared/advice) 管理建议的有限信号、模板和发布链路。前端不直接调用模型提供商。

私人助手使用 `requestId` 协议，前端实现位于 [assistant/chat](../../src/features/assistant/chat)，服务端通过受检 RPC 领取和提交请求。协商的私人草稿与授权摘要分开；共享记忆和给对方的建议不能直接复用另一人的私人草稿或原始私人记录。

## 数据、记忆与后台调度

[migrations/](../../supabase/migrations) 维护数据库结构、RLS、授权、来源版本和受检 RPC。修改已存在的线上历史迁移会破坏迁移链；新结构通过后续迁移演进。测试种子单独放在 [seed/](../../supabase/seed/README.md)，不自动插入真实账号数据。

记忆处理包括个人偏好、个人推断画像、共同模式及确定性事实。前端记忆页面与模型上下文使用受检服务/RPC，来源修改、删除、撤权和成员变化会影响派生产物的有效性；不能仅凭前端卡片是否仍显示来推断后端是否允许模型继续使用。

| 调度 | 安装入口 | 源码行为 |
| --- | --- | --- |
| 每分钟 review 心跳 | [review-cron.sql](../../supabase/setup/review-cron.sql) | 领取周期回顾；调用同一条 `runAdviceBatch` 建议链路；处理到期注销及治理清理 |
| 每五分钟 memory 心跳 | [memory-cron.sql](../../supabase/setup/memory-cron.sql) | 处理确定性事实、治理清理、每日窗口积压及重试 |
| 每日推断截止点 | [060 迁移](../../supabase/migrations/202611010060_daily_memory_consolidation.sql) | 北京时间 08:00 截止，按同范围和完整授权快照聚合变化，再按内容容量拆批 |

记忆推断统一使用 `claim_daily_memory_job` / `finish_daily_memory_job`；`claim_extraction_job` / `finish_extraction_job` 只处理仍需要的确定性事实索引。当前记忆策略取消旧的每批六条、人均/全站次数上限和旧推断协议兼容，超出容量的完整记录保留待处理。其他业务的额度不因此取消。具体输入边界、失败恢复和发布顺序见[每日整理计划](../plans/记忆每日整理实施计划_2026-11-01.md)。

关系建议只有一条任务、上下文、模型信号与发布链路，以及一个关系建议开关。已确认偏好是可选上下文，缺失时使用空列表，不切换另一套 worker 或发布权限。

## 配置与发布依赖

前端公开配置见 [.env.example](../../.env.example)。模型 Provider、模型密钥、service role 与 worker 密钥保留在服务端；cron 通过 Vault 取对应端点和密钥。设置示例不代表目标云项目已经配置成功。

通常先应用目标环境尚未执行的数据库迁移，再部署配套函数和正式前端。每日记忆策略切换还需按计划暂停调度、更新迁移和 worker、恢复心跳；界面中的完整来源和直接撤回依赖 061/062 迁移与配套 `wish-cards`，见[界面调整记录](../implementation/界面交互调整完成说明_2026-11-03.md)。发布前须查实际迁移与函数版本，不能根据本地文件存在与历史报告判断已上线。

## 测试与验证边界

| 入口 | 覆盖范围 | 不代表什么 |
| --- | --- | --- |
| `npm test` | Vitest、PGlite 权限与数据库语义、模块边界等；配置见 [vitest.config.ts](../../vitest.config.ts) | 不等同 Supabase 网关、真实并发或线上状态 |
| `npm run test:e2e` | [tests/playwright.config.ts](../../tests/playwright.config.ts)，独立 Demo 的浏览器交互 | 不验证正式云服务 |
| `tests/playwright.memory.config.ts` 与 `tests/playwright.p0/p2/p3/p4.config.ts` | 正式页面配合本地拦截后端的合同与交互测试 | 不证明真实 JWT、模型或云部署 |
| `npm run test:styles` | [样式回归](../../tests/e2e-styles/README.md)，整合前截图与计算样式基准 | 不替代交互或数据库测试；不同系统字体可能存在差异 |
| `npm run test:live` | [tests/playwright.live.config.ts](../../tests/playwright.live.config.ts)，需要实际环境与测试账号 | 不能在缺少凭据时用 Demo 结果代替 |
| `test:p0:postgres`、`test:p2:postgres`、`test:p3:postgres`、`test:p4:postgres` | 独立 PostgreSQL 的真实事务与并发验证 | 不自动验证目标云项目或手机网络 |
| `npm run check:edge` / `test:edge` | Deno 类型与 Edge 逻辑测试 | 不证明真实提供商响应、时延和成本 |
| `npm run eval:p2` / `eval:p4` | 合成输入合同与基线，默认无模型调用 | 不证明真实用户效果或模型质量 |
| `npm run check:docs` | 仓库内 Markdown 文件链接与可选证据分类 | 不联网验证外部文档或云端配置 |

浏览器配置、测试数据和测试结果应一起阅读。历史验收结果统一保存在[实施记录](../README.md#实施与验收记录-implementation)与[审计报告](../README.md#审计与诊断-reports)，不会因为本文更新而自动升级为本轮验证结果。

## 维护约定

按业务在 `src/features/` 和对应服务端模块修改实现；跨业务组件才上移到公共层。Demo 单独维护，样式按职责修改，不增设历史版本覆盖层。新增数据库行为使用新迁移，手动联调数据放 seed。文档按[导航分类](../README.md)归档，并同步链接、生成脚本和读写权限。

旧的[2026-10-29 结构审查](../archive/2026-10/项目结构与审查索引_2026-10-29.md)只作为历史快照保留，不再承担当前架构入口。
