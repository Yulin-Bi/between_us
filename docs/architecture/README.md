# 知间 · 系统架构

2026-12-20 核对香港后端，数据库迁移到 158。本文描述正式 Web、Android 客户端与香港后端。部署和恢复步骤见[运维手册](../operations/DEPLOYMENT_AND_OPS.md)。

## 总体拓扑

```mermaid
flowchart TD
  Web[正式网页 zhijianapp.online] -. 域名解析 .-> DNS[Cloudflare DNS]
  Web -->|HTTPS 直连香港| Caddy[zhijian-caddy]
  Caddy --> WebStatic[当前版本与跨版本静态资源]
  APK[Capacitor Android APK] --> LocalWeb[内置 WebView 静态资源]
  Web & APK -->|直连 api.zhijianapp.online| CaddyAPI[Caddy 反向代理 SSE]
  Web & APK -->|直连 db.zhijianapp.online| CaddyDB[Caddy 反向代理 Kong]
  CaddyAPI --> Agent[zhijian-agent-server openJiuwen 0.1.22]
  CaddyDB --> Kong[zhijian-sb-kong API 网关]
  Kong --> Auth[zhijian-sb-auth GoTrue v2.170.0]
  Kong --> Rest[zhijian-sb-rest PostgREST]
  Kong --> RT[supabase-realtime WebSocket]
  Auth & Rest & RT --> PG[(zhijian-sb-db PostgreSQL 15 + pgvector)]
  Agent -->|Docker 内网| Kong
  Agent -->|asyncpg + pgvector| PG
  Agent --> LLM[对话与向量模型]
  Auth -->|SMTP SSL 465| Exmail[腾讯企业邮]
  Auth -->|Docker 内网 :8090| MailTpl[Caddy 邮件模板静态服务]
  Demo[独立原型 demo1/src/] --> Local[浏览器本地存储]
```

香港服务器运行 Caddy、Agent 和五个自建 Supabase 容器。图里的 Caddy 静态文件服务和两个反向代理属于同一实例。`www` 在 Caddy 返回 301，主站、`www`、`api`、`db` 均只用 Cloudflare 解析域名。Android 从包内加载界面，与网页共用业务服务。模型推理、向量生成和邮件投递依赖外部服务。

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
├── supabase/migrations/         # 按文件名顺序应用的 PostgreSQL 结构、权限与 RPC 迁移
├── demo1/                       # 独立本地交互原型（与正式前端构建期强隔离）
├── openjiuwen-assets/           # 开源社区资产包（7 项全类型 Hub 资产：Plugin/Expert/Skill/Expert Team/MCP/SwarmSkill 与上游 PR 说明）
├── scripts/                     # 文档校验、Android 深链配置、数据库测试脚本
└── docs/                        # 现行架构与运维文档
```

## 正式前端

- **首屏与拆包**。[index.html](../../index.html) 按主题为访客预载欢迎页主图，根路径检测到已有会话时跳过该预载。[Vite](../../vite.config.ts) 拆分公共依赖，[应用入口](../../src/app/app.tsx) 按路由懒加载，恢复会话后为已登录页面加载 `member.css`。样式边界见[样式说明](../../src/styles/README.md)。
- **信纸字体**。[letter-font.ts](../../src/features/reviews/letter-font.ts) 按需加载霞鹜文楷 Lite，等待超过 450 毫秒时先使用备用字体。
- **缓存与分页**：
  - [全局 QueryClient](../../src/main.tsx) 默认 `staleTime: 120s`、`gcTime: 15min`，关闭窗口聚焦及重新连接时的全局重取。应用按场景处理前台恢复、写入后的缓存失效和实时推送。
  - [个人记忆](../../src/features/memory/service.ts)和[来源记录](../../src/features/memory/source-records.tsx)单独设置缓存回收。切换身份时，写入必须与发起时的账号一致，见[会话边界](../../src/lib/session-boundary.ts)。
  - [空间列表](../../src/features/spaces/service.ts)通过 `space_directory` 一次读取空间和卡片摘要，其他页面按需读取 `relationships`。成员变更时仅订阅当前账号的 `membership_signals`，收到通知后重新核对权限。[空间首页](../../src/features/spaces/summary.ts)通过 `space_home` 一次读取计数、版本和最多三条待完成约定，详情页单独分页。
  - [联网与前台恢复](../../src/lib/connection-recovery.ts)在页面可见且联网稳定 350 毫秒后[复核当前权限和数据](../../src/lib/foreground-refresh.ts)，包括个人记忆状态。普通前台切换保留 15 秒间隔，待处理的联网复核不受此限制。网页离线时暂缓首次[加载新路由](../../src/app/lazy-page.tsx)，联网后仅打开仍停留的页面。不会自动重放写入。
  - [数据库实时订阅](../../src/lib/realtime-postgres.ts)在同一登录会话内复用相同过滤条件。最后一位订阅者退出时立即退订。若频道从挂载到退出不足 400 毫秒，新订阅在原有 0–200 毫秒随机等待外最多再等 250 毫秒。连续切页时额外等待以最近一次发起订阅后 1 秒为限，补读计时独立。页面隐藏后启动 30 秒退订计时，最后一个频道退出后 SDK 再启动 2 秒空连接释放计时。浏览器调度和退订确认可能延长实际等待。
  - [断线重连](../../src/lib/realtime-timing.ts)的首次等待随机分布在 0.75–5.75 秒，后续等待最长 10 秒。SDK 处理网络错误和超时。服务端单独关闭频道时，网页仅为仍在使用的频道退避重订，退订或切换账号后旧订阅不会复活。
  - [补读机制](../../src/lib/realtime-active.ts)区分频道加入与数据库过滤器就绪。首次挂载等 1.2 秒，已就绪的频道中断后随机等 1.2–5.2 秒。如果仍未就绪，先补读一次，此后每隔 30–60 秒补读。每次收到 `postgres_changes` 就绪确认都停止兜底并补读最新状态。断线期间的每个中间状态可能无法重放。
  - 记录按[北京时间](../../src/lib/date-groups.ts)分组，按日期筛选使用[日历组件](../../src/components/calendar-picker.tsx)。

## 后端服务与业务路由

### 1. `agent-server`（`api.zhijianapp.online`）

后端基于 `FastAPI` 和 `openjiuwen==0.1.22`。完整路径和请求模型见[路由定义](../../agent-server/app/main.py)。

[认证桥接](../../agent-server/app/auth.py)仅合并同进程、相同凭据的并发普通校验，已验证身份按摘要缓存，最多 128 项，最长 60 秒且受凭据过期时间限制。敏感操作逐次远程验证。单个等待者退出不会中断其他调用，最后一个等待者退出会取消未完成的请求。

私人助手、协商生成与建议反馈共用[前台 AI 队列](../../agent-server/app/foreground_ai.py)。认证后先取得名额，再认领数据库任务。提交成功后释放名额，异常退出时由清理逻辑释放。排队超时或队列满时返回 `503 AI_BUSY` 和 `Retry-After`。新聊天收到此明确拒绝时保留输入，旧请求和结果不明的网关错误仍走状态恢复。后台任务、向量同步及其他进程单独计算。

| 路由前缀 | 职责 | 底层能力 |
| --- | --- | --- |
| `/health`、`/ready` | 存活与就绪分开检查 | `/ready` 检查 Auth、PostgREST 和启用的向量后端，依赖异常返回 503 |
| `/v1/personal-agent` | 空间私人助手（SSE 流式 + `requestId` 协议） | `ReActAgent` + `ContextEngine` + 按需工具 `recall_my_memories` |
| `/v1/negotiation` | 一起决定（私人草稿 → 授权摘要 → 共同提案） | `Workflow(neutral-privacy-mediator)` + `PrivacyFirewallRail` |
| `/v1/relationships` | 创建/加入空间、邀请管理 | 用户 JWT + 受检 RPC |
| `/v1/wish-cards` | 心意卡发送、回复、接受、撤回、删除 | 用户 JWT + 受检 RPC |
| `/v1/advice/feedback`、`/v1/advice/playbook/{relationship_id}` | 关系建议反馈与本人规则读取 | 校验成员身份，按关系和建议接收人隔离。反馈以数据库中的投票为准 |
| `/v1/memory/recall`、`/v1/memory/sync` | 记忆召回与同步 | 按身份和授权处理记忆 |
| `/v1/internal/workers/run` | 内部后台任务入口 | 校验 `X-Worker-Secret` |
| `/admin`、`/v1/admin/*` | 运维看板与管理接口 | 管理接口使用独立的 `X-Admin-Secret` |

### 2. 自建精简 Supabase（`db.zhijianapp.online`）

位于 [infra/supabase-selfhost](../../infra/supabase-selfhost/README.md)，包含 `postgres:15.8 + pgvector`、`gotrue:v2.170.0`、`postgrest:v12.2.8`、`realtime:v2.34.47`、`kong:2.8.1` 五个容器：
- 注册与重置密码采用 **6 位邮箱验证码（OTP）**，由腾讯企业邮通过 SSL 465 发送，自定义 Mango 中文 HTML 模板由 Caddy 内部 `:8090` 端口向 GoTrue 提供。
- `public` 业务表启用 RLS，按角色、列权限和受检 RPC 限制读写。`private` 保存后台队列、授权依赖等内部状态，不能把两种 schema 的权限模型混为一谈。

## 数据库结构与迁移

截至迁移 158，正式库的 `public` 有 34 张业务实体表，`private` 有 40 张，合计 74 张。`private.memory_outbox_sweep` 只记录一轮扫描的下一位置和终点，最多一行。统计不含视图、认证表、框架独立 schema。此时[迁移目录](../../supabase/migrations)有 154 个 SQL 文件，158 是最新编号。升级时按目标环境的已应用记录和文件名排序核对，不能按文件数量推算版本。

空间成员变化由 `private.signal_membership_change()` 在原事务内写入 `public.membership_signals`。每个受影响的账号最多一行，包含随机主键、本人 ID 和变更时间。空间成员原表仍用于有权限的查询，已从实时发布列表移除，避免删除事件暴露成员复合主键。通知按本人过滤，行级权限再次限制读取范围。退出者也会收到刷新通知，账号删除时通知随之清理。系统陪伴账号不接收通知。

| 迁移 | 现行行为与验证重点 |
| --- | --- |
| 102–116 | 写入校验账号归属，设置和协商授权绑定版本。旧请求不能在换号后写入另一账号。清理陪伴空间及账号时应覆盖私密笔记、历史版本和级联删除。 |
| [117](../../supabase/migrations/202612140117_retire_shared_tasks.sql) | 移除 `shared_tasks`。协商共识只读，提案保留建议步骤，心意卡生成的约定仍支持双方确认。 |
| [118](../../supabase/migrations/202612140118_shared_extraction.sql)–[119](../../supabase/migrations/202612140119_memory_dependencies.sql) | 共享提取凭据并入 `memory_outbox`，退役每日批次。比较依赖并入 `memory_dependencies`，旧名 `memory_comparison_dependencies` 保留为视图。 |
| [120](../../supabase/migrations/202612140120_advice_job_inputs.sql)–[121](../../supabase/migrations/202612140121_compact_history.sql) | 建议输入快照和时间窗由 `advice_jobs` 管理，清理被替代的历史元数据，保留撤权、重试与防重复投递所需信息。 |
| [122](../../supabase/migrations/202612140122_space_previews.sql) | 空间卡片和首页按有效成员范围取数，首页摘要与约定预览使用同一快照。 |
| [123](../../supabase/migrations/202612140123_personal_insert_gates.sql)–[124](../../supabase/migrations/202612140124_idle_work.sql) | 不同账号可并行新增个人记录。同账号写入仍按顺序处理，编辑、删除、成员变动与撤权保留互斥。新增记录无旧依赖时跳过失效检查，继续处理画像和建议。运行中的建议任务使用租约索引。 |
| [125](../../supabase/migrations/202612140125_update_drift_bottle_moods.sql) | 漂流瓶统一为 15 种心情，迁移历史标签并同步关怀判断。 |
| [126](../../supabase/migrations/202612140126_space_preview_plans.sql) | 连接内复用空间预览、列表与议程版本的查询计划。各次请求仍按当前用户和数据库快照读取。 |
| [127](../../supabase/migrations/202612140127_source_revision_lookups.sql) | 版本触发器按与索引一致的类型和排序规则查询来源表名，让联合主键两列都能参与定位。保留原有互斥、所有者和已退役编号检查。 |
| [12 月 15 日头像](../../supabase/migrations/202612150126_past_limited_avatars.sql) | 个人资料记录已解锁的限定头像，显示名最多 24 个字符。与前一天的 126 文件不同，已发放的授权无需重跑。 |
| [128](../../supabase/migrations/202612150128_space_card_reads.sql) | `space_directory` 合并空间与徽标，`space_member_profiles` 合并成员和资料。心意卡 `wish_card_page` 首屏在同一快照返回列表和待回应数，按时间及 ID 继续翻页。保留旧客户端接口。 |
| [129](../../supabase/migrations/202612150129_calendar_reads.sql) | 生活日历按北京时间汇总月标记，选中日每页展示 20 条。备忘、情绪、心意卡与建议使用 `calendar_active_days`。生活日历优先采用待办截止日，备忘筛选同时标记创建日和截止日。 |
| [130](../../supabase/migrations/202612150130_drift_pick.sql) | 捞漂流瓶只对编号做随机排序，注销名单按次读取，保留跳过已锁行与每日限制。取得个人状态锁后再次检查注销申请。 |
| [131](../../supabase/migrations/202612150131_personal_edit_work.sql) | 编辑有效个人事项且遗忘版本未变时，跳过无关的共享提取。无直接依赖时略过空的递归遍历，仍保留互斥、已引用内容失效及画像更新。 |
| [132](../../supabase/migrations/202612150132_memory_queue_work.sql) | 后台按创建时间和编号分批复核共享任务，每页最多 32 条。领取与过期租约回收各自设限。跨批释放锁，逐次重新检查来源和授权。 |
| [133](../../supabase/migrations/202612150133_cross_source_candidates.sql) | 跨来源筛选先排好账号和历史记忆的顺序，再逐条核验资格，凑够一页即停。达待确认上限的账号不占名额。完整来源授权、总数和续页位置仍逐次计算。 |
| [134](../../supabase/migrations/202612150134_memory_worker_due.sql) | 仅后台服务可调用 `memory_worker_due()` 检查提取与向量任务。常规 `worker_due()` 复用同一判定，同时返回其他任务的到期标记。 |
| [135](../../supabase/migrations/202612150135_memory_wake.sql) | 在符合条件的共享提取任务和已到期的向量票据写入后，用 `zhijian_memory_work` 发送空通知。领取租约、回滚和未到期的任务不触发通知。 |
| [136](../../supabase/migrations/202612150136_shared_extraction_rpc.sql) | 共享事实的领取、上下文校验和完成合并为一次服务端调用。向量写入前先按本批 ID 和版本筛出候选，再在同一事务的共享锁内校验授权和依赖。 |
| [137](../../supabase/migrations/202612150137_vector_batch_validation.sql) | 向量领取和写回各自按批校验。每条 SQL 内按记忆 ID 复用依赖节点、按来源表和 ID 复用当前授权。保留每条依赖的版本和每个来源的授权快照，写回在共享锁内重新校验。 |
| [138](../../supabase/migrations/202612150138_batch_consent_invalidation.sql) | 批量撤销记忆授权时合并失效更新、递归上下文遍历和清理入队。按来源单独处理个人画像，直接授权已覆盖的记忆不重复核对快照。涉及共享来源的比较子项保留逐条处理，保证必要的重新提取。 |
| [139](../../supabase/migrations/202612150139_personal_portrait_count.sql) | 个人记忆概览按需精确计数。逐条检查来源状态和授权快照，普通画像在当前查询内复用等价授权，比较画像分批校验依赖与版本。启动、偏好编辑和列表分页不变。 |
| [140](../../supabase/migrations/202612150140_plaza_write_limits.sql) | 广场发帖和评论按账号、操作类型分别排队。在默认的读已提交隔离级别下，获取事务锁后用新语句检查最近 60 秒内的记录。评论使用作者与创建时间组合索引，在锁住目标帖前完成计数，写入前仍复核可见性。 |
| [141](../../supabase/migrations/202612150141_chat_history_window.sql) | 私人助手按会话选取近期原文和早期摘录。遇到失效历史时，批量检查依赖并向后传播失效结果。保存时省去已由更新消息覆盖的直接依赖，仍保留完整的撤权路径。 |
| [142](../../supabase/migrations/202612150142_account_retention_export.sql) | 删除前批量解除聊天结果引用，删除私人来源时跳过没有记录的依赖路径。按当前授权分页导出个人记忆。用部分索引定位停用聊天节点和可导出记录，按日期给四张历史表加 BRIN 索引。 |
| [143](../../supabase/migrations/202612150143_personal_chat_queue.sql) | 私人助手通过排队控制高峰负载。新对话与续聊不再消耗其他功能的 AI 次数，仍以请求 ID 防止重复生成。 |
| [144](../../supabase/migrations/202612150144_membership_signals.sql) | 成员变更仅向受影响的账号发送刷新通知，列表和成员信息仍按当前权限读取。 |
| [145](../../supabase/migrations/202612150145_realtime_publication.sql) | 仅发布成员刷新通知、协商、心意卡和轻量约定。移除投票、卡片回复和关系建议的实时发布，原表、权限与查询保留。 |
| [146](../../supabase/migrations/202612150146_shared_extraction_checks.sql) | 共享记忆的认领、上下文读取和保存各校验一次当前授权。仅接受三类共享来源，每步重新核对快照、未删除状态和来源版本，保留原锁和租约。 |
| [147](../../supabase/migrations/202612150147_bounded_retention.sql) | 分批清理历史记录和终态任务凭据，为到期归档与建议投递历史增加时间索引。保留原来的到期和保护条件。 |
| [148](../../supabase/migrations/202612150148_wish_card_mood.sql) | 保存心意卡心情，在列表返回原始选择。 |
| [149](../../supabase/migrations/202612190149_recipient_advice_playbook.sql) | 反馈规则按关系和接收人隔离，退出关系后级联清理。旧规则无法确定归属，备份后清除，保留投票和建议。移除按空间直接读写规则的两个 RPC。 |
| [150](../../supabase/migrations/202612190150_advice_delivery_actions.sql) | 投递记录允许 `gentle_check_in`。不发送时使用 `none` 完成任务，不生成投递记录。 |
| [151](../../supabase/migrations/202612200151_extend_chat_recall.sql) | 新增仅服务端可调用的 `extend_chat_recall`，复核较早的记忆并把通过授权的引用追加到当前聊天快照。 |
| [152](../../supabase/migrations/202612200152_generation_context.sql) | 协商生成取得本轮议题及可用的上一版公开提案。主动关怀独立统计新增待办，复核后才读取近期卡片。 |
| [153](../../supabase/migrations/202612200153_memory_conflicts.sql) | 复核候选摘录、来源和旧记忆版本。用户确认替换时保留每条来源的授权。 |
| [154](../../supabase/migrations/202612200154_negotiation_recall.sql) | 新增限服务端访问的 `extend_negotiation_recall`，把复核通过的较早共同事实加入协商快照。 |
| [155](../../supabase/migrations/202612200155_todo_portrait_progress.sql) | 只勾选或取消完成待办时保留依据正文生成的个人记忆。依赖完成状态的读取仍按新版本复核。 |
| [156](../../supabase/migrations/202612200156_long_term_comparisons.sql) | 个人记忆比较窗口已满且出现明确更正时，最多补入三条已确认的旧事实。 |
| [157](../../supabase/migrations/202612200157_agreement_vector_reuse.sql) | 共享约定只切换完成进度时，在同一事务内按新授权和版本复用符合条件的标题向量。 |
| [158](../../supabase/migrations/202612200158_private_delete_work.sql) | 保留待办进度更新规则，恢复私人来源删除时跳过无依赖的递归查询和共享提取。 |

## 私人助手怎样找回较早的记忆

初始快照最多包含 5 条明确偏好、32 条个人推断和 32 条共享记忆。助手按需调用回忆工具。只有首批已满的范围才会向前查找，按当前账号或关系精确计算余弦相似度，复用同一次查询向量。短词或嵌入服务不可用时，可在已带版本的向量记录中按完整字面查询。新记录尚未同步、旧记录缺少版本、或较高分候选被剔除时，可能找不全。

每次查询每个范围最多提交 12 条候选的编号和版本，最多补充 6 条。数据库重查来源、授权、成员状态和版本。聊天还检查请求租约和快照时间，快照累计上限为 117 条。服务端核对正文摘要，聊天保存时复核快照，仅把实际使用的记忆写入回答依赖。独立召回接口不追加聊天快照。

[排序规则](../../agent-server/app/memory/relevance.py)使用原始余弦值。香港环境的 `text-embedding-v3` 语义门槛为 0.65，其他模型默认 0.48。字面强匹配可独立入选。对明确问费用、时刻等单一量值的问题，还需有相应证据。时间权重只影响排序，最大降幅为 2.25%。归档、过期、撤权或已失效的记录仍受原有规则限制。

## 数据导出、删除与回收

[导出](../../src/features/auth/privacy.tsx)在每页请求中绑定发起账号。个人记忆通过 `export_personal_memory_page` 分页，按不可变 ID 升序扫描，每批最多 500 条，分组校验来源。第一页带偏好设置，后续页只取记忆。只以 `next=null` 为结束条件，短页仍可能有下一页。保留原 JSON 中的 `personalMemory.memories` 和其他字段。跨页修改可能反映在文件中，已经写入的内容不会向后追溯。浏览器下载仍需保留完整 Blob，Android 通过原有分块接口写入。

普通聊天删除保留请求重放键，同时解除已删除结果的引用。删除的原文会立即失效。后台从没有入边的停用消息向祖先回收，仍存在的消息、有效输入快照和外部引用受到保护。单批容纳不下的封闭依赖环会保留。常规维护后，调度器最多追加 30 个单独事务，每批最多 100 个节点，批间让出 150 毫秒。无进展时结束，8 秒后不再发起下一批。

历史清理有独立的追加批次预算。常规维护后，只有定时调度器会调用 `prune_retention_backlog`，每次调用在一个事务中完成。每轮最多追加 30 批，批间等待 150 毫秒，8 秒后不再发起下一批。遇到零进展或异常就停止，本轮未完成的工作留到下次维护。聊天回收和历史清理分别计时。手动运行只执行常规批次，演练不写数据。

- 每类历史记录每批最多删除 500 条。聊天输入快照与记忆上下文快照须过期超过 7 天。非运行中的关系建议任务、已处理的建议来源事件、终态记忆队列记录和建议投递记录分别以创建、处理、创建和投递时间为准，超过 30 天才删除。记忆审计记录保留 365 天。
- 另清除最多 500 个超过 7 天的终态上下文令牌，最多归档 100 条到期记忆，处理最多 100 条待清除记忆任务。已确认偏好、资料条目来源和来自轻量约定或提案的共享事实仍受归档保护。补充清理不会推进待提取事件的授权检查游标。

## 模型来源与排队

私人助手默认使用知间模型。两种模式均不限制每日次数，不强制间隔 5 秒，同一会话仍须等待上一轮结束。账号登录、授权快照、工具读取、撤权和保存前复核适用于两种模式。每个进程共用 8 个前台执行位，平台和个人各有一条先进先出队列，同时有人等待时轮流放行。 平台聊天在近期新回答保存足够快且个人队列无人等待时可以临时增加等待位。排队满 12 秒仍无进展时提前返回繁忙。具体门槛及关闭方法见[运维手册](../operations/DEPLOYMENT_AND_OPS.md)。

个人模式仅支持用户本人的 DeepSeek Flash。通过 HTTPS 提交专用 Key，服务端调用官方模型列表验证权限。浏览器标签页保存加密票据，服务进程仅保存临时解密材料。登录会话和账号参与校验。解除连接会注销票据，服务重启或 8 小时后须重新连接。个人请求只走独立接口，失败时由用户明确选择是否切回知间。个人密钥只在对应用户主动发起的私人助手请求中用于模型调用。向量、后台、协商任务仍走各自的平台配置。

## 私人助手的长会话

数据库仅从当前用户、空间及会话中选取候选。日常请求最多取最近 1,024 条、约 144 KiB 原文。消息包含「回顾整个对话」「从头总结」等表达时，扩大到最多 3,072 条、约 512 KiB。更早的记录按时间分段，最多选取 64 条，每条取前 320 字。快照只保存消息引用与模式，取出内容、调用工具和提交回答时继续校验权限。遇到含历史或可撤回来源的请求，交付正文前必须先通过保存校验。

[Agent](../../agent-server/app/agents/chat_context.py) 用 `cl100k_base` 估算近期原文的 Token 数，日常上限为 32,768，回顾模式为 106,496。对窗口外的候选重新摘录，优先保留开场、纠正、决定和相关片段。早期摘录与补充引文合用 4,096 的预算，按原时间顺序编号，每组内部按编号排列。读取工具共用 8,192 的记录预算。系统提示、当前问题、工具定义和输出另计，实际计费以模型服务商为准。摘录无需额外模型调用，可能遗漏早期细节。

私人助手使用 `deepseek-flash` 时，第一条系统消息保留固定规则，沟通偏好单独放在下一条系统消息中。其他供应商仍用单条系统消息。历史记录中的系统角色始终被过滤。每次从当前授权快照选取摘录后，用不依赖问题的顺序估计哪些短摘录适合保留在近期原文之前。问题带出的其余摘录和从长消息中截取的片段，以用户角色放在近期原文后、当前问题前。两组都只作引用，时间上均早于近期原文，冲突时优先采用最新更正。

命中率按服务商返回的实际输入 Token 加权。首次对话、资料变更、窗口滑动、额外工具结果和服务商缓存状态都会影响命中。排查时分别核对整段会话、连续后段、工具首调与后续请求，同时检查模型有没有实际查到目标记录。

### 私人助手的模型请求和用量统计

平台和个人密钥聊天都从[模型配置](../../agent-server/app/llm.py)读取温度、单次响应 Token 上限和超时。个人密钥请求的服务商、模型和地址固定，使用独立连接。协商、复盘等业务继续覆盖各自的生成参数。

同一模式下，[工具名称和定义](../../agent-server/app/agents/personal_assistant.py)保持稳定。每轮独立分配 Agent 和工具注册编号，绑定当轮身份、请求与租约。只有当前会话声明的工具可以执行，结束时注销工具和回调。没有跨用户共享回答、备忘或记忆查询结果。

历史问答只含正文。先前的查阅过程及工具原文不会在下一轮重放，模型有时因此直接仿照历史答案跳过查询。[本轮查询识别](../../agent-server/app/agents/chat_reads.py)只分析当前用户消息，识别明确的中文查阅要求和拒查表达。拒绝的读取工具不注册。平台和个人密钥使用非思考模式的 `deepseek-flash` 时，[请求适配器](../../agent-server/app/agents/chat_transport.py)通过 `tool_choice` 指定当前需要的备忘或长期记忆工具。若要求两类记录，按提及顺序查完后恢复自动选择。每个工具仍按原授权和预算读取。空结果算作查询完成，缺少必需的查询或读取失败时不交付猜测答案。未识别的表达和其他模型仍由模型自行选择可用工具。

排查漏查时，分开记录明确要求的工具、实际执行的工具、结果条数和回答是否符合记录。不要记录真实问题、工具原文或密钥。指定工具及拒查时调整工具列表可能降低缓存命中率，比较费用时要单列过去漏查而少发出的请求。

管理员概览的 `modelUsage` 由[模型用量统计](../../agent-server/app/llm_usage.py)提供，按平台聊天、个人密钥聊天、其他模型任务分组。每组从当前进程启动起累计 Chat Completions 请求尝试，包括参数回退后的重试。流式用量按最后一份有效累计数据计算。未收到用量的请求单独计数，未知缓存状态的输入不参与命中率分母。未统计向量、余额查询或供应商折扣。历史窗口的本地估算不能代替服务商返回的用量。

## 后台任务与大模型调用

[后台调度器](../../agent-server/app/workers/background.py)启动 15 秒后首次检查。常规任务约每 40 秒检查，维护和跨来源筛选默认每 60 分钟触发一次。共享提取与向量同步在空闲时约每 10 秒检查，有到期工作时约每 2 秒跟进。[监听器](../../agent-server/app/workers/memory_wake.py)收到提交提示后，仅在空闲时提前检查，先等 250 毫秒合并通知。若这段时间又收到至少 5 条通知，再等一轮，合计最多 3 秒，最迟仍按原定时间检查。忙时、错误退避期和其他后台任务保留各自节奏。实际领取、授权、重试和确认均以数据库队列为准，未接到通知的工作由轮询处理。下表列出默认调度规则，实际参数见[后端配置](../../agent-server/app/config.py)与部署环境。

| 任务 | 触发粒度与门禁 | 说明 |
| --- | --- | --- |
| **跨来源个人记忆提炼** | 默认间隔 72 小时，北京时间 00:30 至 08:30 前运行。至少 3 条新动态且累计 ≥60 字 | 推进消费水位，避免重复处理 |
| **共享记忆提取** | `process_shared_extraction()` 每次处理一条有效来源或一页失效事件，每满三次让出约 15 毫秒 | 原文、租约令牌与证据留在数据库。逐条复核来源版本和授权，单独统计成功、失败和跳过的页数 |
| **pgvector 向量同步** | 增量同步确认态记忆，撤权、归档或遗忘时清理对应向量 | 香港环境在 `dashscope.aliyuncs.com` 使用 `text-embedding-v3`。每次领取只对通过校验的共享记忆生成文本。后台每轮领取最多 30 条变更，按[每请求最多 10 条文本](https://help.aliyun.com/zh/model-studio/text-embedding-synchronous-api/)拆分。若提取仍在运行，一次连续处理只在首次领取前等它最多 250 毫秒。按用户同步仍最多领取 32 条，无此等待。其他模型或端点维持每请求 8 条和每轮 32 条 |
| **周期生活与情绪回顾** | [双周排期](../../supabase/migrations/202612140085_plaza_pagination_and_biweekly_reviews.sql)，生活回顾为北京时间周六 08:00，情绪回顾为周日 08:00，分别授权 | 默认至少 4 条有效记录且合计 60 个非空白字符，每条至少 2 个非空白字符。[补跑按原排期划分窗口](../../supabase/migrations/202612140113_memory_events.sql) |
| **关系建议生成** | 根据建议任务队列领取和处理 | 校验输入快照、授权和发布条件，避免向另一方展示私人原文 |
| **Mango 主动关怀** | 默认在北京时间 11 时和 20 时评估，评估间隔 24 小时，卡片冷却 72 小时 | 只有满足信号条件时才调用模型 |
| **到期注销清理** | 常规检查发现 7 天冷静期已到的申请后领取 | 每页按账号 ID 取 5 条，数据库重新核对到期时间，再清理业务数据、匿名化并封禁身份、确认完成。失败项保留供下轮重试，整页失败时等下一次常规调度再向后扫描。游标仅在进程内保存，重启后从头扫描 |

## 记忆增量更新与冲突处理

[跨来源提炼](../../agent-server/app/memory/consolidation.py)一次读取最多 15 条新增记录和 25 条可比较记忆。只向模型传递批内编号和必要字段。模型在同一次输出中提供摘录并判定新增、重复或冲突。服务端核对原文和编号，数据库校验来源授权、版本和票据，异常时整批保留供重试。字面相似不再直接判为重复，否定、时间和数值变化可以进入候选。

优先取最近的有效记录。窗口已满时，从已授权来源中选取至多三个明确的中文更正片段，按共同词组、偏好表述和时间或数量单位查找本人可用的较早事实。保留最近 22 条，剩余位置按匹配情况补充，仍需检查每条候选的来源链和空间。该筛选可能遗漏隐含变化和完全不同的措辞。它只影响模型能比较哪些事实，替换仍由本人确认。

共享约定以标题计算语义向量，展示和召回正文保留当前完成状态。进度改变时仍然作废旧记忆、旧向量和依赖它的结果。仅在同一约定、同一空间、标题与授权快照不变且向量模型、维度和摘要都匹配时，才把向量写给复核后的新记忆。后台继续处理变更票据。旧格式、正文修改或校验失败时沿用常规异步流程，撤权或删除后不能沿用。

冲突候选只有在旧记录的账号、空间、类型、标签、版本和授权均匹配时才提供替换关联。用户可选择并存或替换。替换时先保留旧记录的来源和授权依赖，再归档旧项。后续删除来源或撤权仍会使派生记忆失效。

待办完成状态不参与画像提炼。仅完成状态变化时，可沿用授权一致的原有画像，仍递增待办版本并更新尚未处理的票据。改正文、撤权、遗忘和删除不会走此路径。聊天工具、复盘和关怀继续检查最新状态。共享约定正文包含完成进度，进度变化仍会重新索引。

[向量服务](../../agent-server/app/memory/dual_domain.py)在同一进程内按账号、空间和正文合并批次中或仍在执行的相同计算。查询另按发起者和空间隔离。请求完成后不缓存查询结果。每个文档写回前单独复核版本和授权。

## 协商、复盘与主动关怀的上下文

[协商](../../agent-server/app/agents/neutral_mediator.py)只在取得本次生成资格后读取议题、双方已授权的摘要和共同事实。上一版必须属于同一空间的同一场协商，已经失效且有修改票，才会附上公开标题和描述。重放请求只返回已处理标记。沟通偏好按允许的代码转成说明，重复事实合并。授权摘要及本轮修改意见都参与原句检查，重写时不把触发检查的原文放进系统指令。

已有三条近期共同事实时，[协商检索](../../agent-server/app/memory/negotiation.py)检查当前空间是否还有可查询的向量。仅公开议题中至少有四个字母、汉字或数字时才查询。最多复核 12 个候选，从当前已授权账本补入至多三条，记录到本次协商快照。排序阶段限时 1.5 秒，超时后重新核对原快照。权限或租约失效时停止生成。私人摘要和修改意见不参与向量查询。

[复盘](../../agent-server/app/agents/recap_engine.py)保留备忘或情绪主线。另一类记录要经授权和快照复核才作为背景。用北京时间排列记录，长文保留开头与结尾，多条记录尽量兼顾期初和期末。最多取四期回顾、八条已确认记忆，按各类材料的实际长度分配预算。3,600 Token 是用本地分词器估算的整段资料 JSON 上限，不包含系统指令和响应。没有往期或跨来源证据时，移除对应的趋势或关联字段内容。

[主动关怀](../../agent-server/app/agents/mango_care.py)在最近 72 小时内筛选上次评估后新建且仍获授权的记录。有困扰信号或至少三条未完成的新待办时才进入复核。候选队列不含正文，模型只收到精简的情绪记录、新增未完成待办的样本数量、北京时间及同一陪伴空间最近至多三张未撤回的 Mango 卡片类型、状态和主题。待办正文留在服务端检查照抄，旧卡正文仅供本地去重和提取主题，不读取聊天记录。最新记录明确要求免打扰或没有有效信号时，跳过模型。检测到常见的任务结果推断、重复文案或长段照抄时不发卡。发送前仍要复核授权和记录版本。

## 测试与验证边界

| 命令 | 覆盖范围 |
| --- | --- |
| `npm run check` | TypeScript、ESLint、默认文档链接检查、Vitest 和正式构建。具体测试集见 [Vitest 配置](../../vitest.config.ts) |
| `npm run check:docs` | 检查[脚本](../../scripts/check-docs.mjs)的默认文件集，扩展检查见[文档导航](../README.md) |
| `npm run test:p4:postgres` | 在独立 PostgreSQL 容器里测试迁移和并发，详见[数据库测试](../../supabase/tests/README.md) |
| `pytest agent-server/tests` | `agent-server` 单元测试（路由、隐私护栏、记忆、工作流、后台任务门禁） |
| `npm run test:e2e` / `npm run test:styles` | 独立 Demo 交互测试 / 正式前端样式回归 |
| `npm run android:apk` | 构建正式前端 → Capacitor 同步 → 深链配置 → Gradle Debug APK |
