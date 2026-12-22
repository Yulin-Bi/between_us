# 知间 · 生产部署、域名与运维配置

### 2026-12-22 决赛体验与助手自主查询

北京时间 22:23，正式数据库、Agent 和网页已完成切换。网页版本为 `sync172-26807a49`，Agent 镜像短 ID 为 `3e0e2d079c2d`。数据库在同一事务应用迁移 169–172，`public` 和 `private` 共 75 张表。Android 未更新。

- 升级前备份数据库、Agent 源文件与旧网页。隔离恢复后验证迁移、事务回滚、再次应用、角色权限、向量索引和旧接口。网页在隔离目录往返切换，核对 107 组压缩资源。候选镜像 895 项测试通过，前端 672 项通过。
- 正式网页用两个合成账号在 375、390 像素视口验证登录、邀请、私人记录、双稿回看、选择分享和收回。共同建议首次生成返回 422，保留两份稿件。手动重试后生成成功，双方接受同一版后显示只读约定。未确定首次被拦截的具体原因。
- 两个账号各有 1 条和 2 条当天到期且未完成的待办。对同一句“今天到期未完成的待办有几条”分别答 1、2。补充问法、逾期和明日统计也与记录一致。5 次均检查工具来源和消息回读。此项为定向复测，不替代长时间稳定性验证。
- 测试账号和关联数据清理后 15 项残留计数均为零。33 项业务快照中仅记忆审计增加 3 条。就绪检查、后台监听和网页新旧入口通过。
- 回退前确认当前版本及备份可用性，暂停受影响写入并另做新备份。前一版网页为 `p32-ui-23229cf6-r1`，Agent 为 `fba2f371177c`。保留兼容的数据库结构和本次新增数据。旧服务缺少新的授权与历史过滤保护，恢复服务前必须复测隐私边界。下节数据库回退步骤只适用于当时版本。

### 第三十二阶段

2026-12-21 01:14（北京时间），香港正式网页切至 `.releases/p32-32d8f217`，Agent 镜像 ID 为 `sha256:fba2f371177ce49fc55fc8d34837e89d43248712d6bc2dcc0183dc60d8205cae`。数据库用同一事务应用 [167](../../supabase/migrations/202612210167_negotiation_editions.sql) 和 [168](../../supabase/migrations/202612210168_private_alignment_input.sql)，保留 74 张业务表。新增私人整理、按版本回看双稿、选择一份向对方分享。Android 未发包。详见[协商验收](../architecture/API_AND_VECTOR_MEMORY_AUDIT.md)。

发布目录 `~/zhijian/releaseP32.32d8f217/`。数据库备份为 `pre/zhijian-pg-20261220T171216663485296Z.dump`，旧 Agent、旧网页和镜像记录分别为 `previous.tar.gz`、`previous-web.tgz`、`previous.id`。校验清单 `SHA256SUMS` 的 SHA-256 为 `572c1460f1c6aa1370c1e86b79c6be14e7f3f1c672ed8ede47162547dc2b15d1`。

隔离恢复 166，演练升级、兼容回退、再升级，两次升级后的结构一致。验证 RLS、版本分享与收回、旧授权测试及向量查询。隔离网页演练往返切换，验证 106 组压缩资源。正式环境核对健康、后台监听、管理鉴权、网页新旧入口和协商资源。公网 390、375 像素视口分别登录两名专用用户，完成建空间、加入、私密笔记与助手隔离、私人整理、双稿回看、分享切换和撤回、另一方直接提交、双方同意与只读共识。测试用户和关联数据 11 项检查归零，业务快照仅记忆审计增加 3 条。

**回退至第三十一阶段**

1. 核对没有后续发布，暂停受影响的写入，留存当时版本和新备份。校验上述清单以及 `before.sha`、`rehearsed.sha`、`web-drill.sha`、`current-app.sha`。确认 `previous.id` 指向下节的 `ffb2d6579667` 镜像。
2. 用 `python3 ~/zhijian/publish-web.py rollback p31-ef313901` 切回旧网页。按第 6.2 节切回旧镜像。从隔离解包的 `previous.tar.gz` 恢复 `changes` 中原有四个文件，把新增的 `app/agents/brief_alignment.py` 和 `app/agents/negotiation_privacy.py` 移出应用目录，核对 `old.sha` 与容器内容。
3. 如果需要回退数据库接口，待新版请求退出后，用具备相应权限的数据库账号以 `ON_ERROR_STOP=1` 执行发布目录的 `reverse.sql`。它会关闭原稿分享，恢复旧接口并保留两列及已保存的原稿。不得用旧转储覆盖发布后的写入。检查 PostgREST、登录、笔记隔离、旧版提交与撤回、后台监听，再开放流量。重启后个人密钥需要重连。

### 第三十一阶段

2026-12-20 23:33（北京时间）香港正式环境的 Web 切到 `.releases/p31-ef313901`，Agent 镜像 ID 为 `sha256:ffb2d657966737a29c0bc2dc42eb824fcd1f2efcbc736f0379d9f4de5dd40975`。数据库保持 166，模型预算和服务器配置未改，Android 未发包。发布修复涉及账号边界、助手、记忆、协商、回顾、手机弹窗及备忘缓存。详见[专项审计](../architecture/API_AND_VECTOR_MEMORY_AUDIT.md)。

发布目录 `~/zhijian/releaseP31.ef313901/`。数据库备份为 `pre/zhijian-pg-20261220T153107974345928Z.dump`，另有 `previous.tar.gz`、`previous-web.tgz`、`previous.id` 和 `old.sha`。在隔离容器恢复数据库，复核结构、业务计数、RLS、授权、Realtime 和向量查询。隔离网页演练发布、回退及再发布，验证 108 组预压缩资源。正式切换后核对新旧入口、健康、管理鉴权及后台监听。专用双账号走通登录、建空间、凭码加入、笔记和聊天隔离、拒查及双方确认后直达共识。测试账号和关联数据的 11 项检查归零，业务表计数仅记忆审计增加 3 条。

**回退到上一版**

1. 先确认没有后续发布和在途写入，记录当前版本并备份。到发布目录核验 `before.sha`、`rehearsed.sha`、`web-drill.sha`、`SHA256SUMS`，核对当前应用目录与 `current-app.sha` 及运行镜像 ID。
2. 执行 `python3 ~/zhijian/publish-web.py rollback align-4gv8cx7p`。核对入口、静态资源和登录页。按第 6.2 节用 `previous.id` 的完整镜像 ID 切换 Agent，前缀应为 `d76113fc83a2`。
3. 从 `previous.tar.gz` 解到隔离目录，按 `changes` 恢复原 `app/` 下的五个文件，使用 `old.sha` 校验磁盘和容器内的应用。回退本阶段无需恢复数据库或改服务配置。Agent 重启使个人 Key 的进程内票据失效。重新检查 API 就绪、匿名管理请求拒绝、后台监听及双账号隔离。

### 第三十阶段后补充发布

2026-12-20 上一版 Web 指向 `.releases/align-4gv8cx7p`，Agent 镜像摘要前缀为 `d76113fc83a2`，数据库保持 166。已发布建议队列统计和网页加载组件，Android 未发包。模型参数和任务调度均未改变。

管理页「任务与巡检」按空间和来源账号统计建议批次。需要至少三条有效记录，覆盖两个北京时间日期。重试、暂停、冷却和已使用的窗口会推迟可处理时间，每批最多十条。超过当批容量或尚未到发送时间的记录单列，不凭最初写入时间触发积压告警。统计权限不足时显示「暂无统计」，不表示队列为空。

本轮发布目录为 `~/zhijian/releaseAlign.4gv8cx7p/`，正式库备份位于 `pre/`，另有 `previous.tar.gz` 和 `previous-web.tgz`。已隔离恢复 166，并演练网页切换、压缩响应及回滚。如需退回第三十阶段，确认无后续发布并核对 `before.sha`、`rehearsed.sha`、`web-drill.sha`、`current-app.sha`、镜像及网页指向。执行 `python3 ~/zhijian/publish-web.py rollback assistant29-7fz5cwh8`。等在途任务完成后按第 6.2 节切回 `previous.id` 中的镜像（摘要前缀 `67e355070944`），还原备份里的 `app/admin.py` 和 `app/admin_ui.html`，校验 `old.sha`。无需恢复数据库或修改模型配置。复核就绪状态、管理员鉴权、后台监听及新旧网页入口。

第三十阶段更新了 Agent 和内置管理页，当时保留了原线上建议队列和加载组件，后由上面的版本补齐。

第三十阶段的最终发布目录为 `~/zhijian/releaseP30.m4q8tf2v-r2/`。正式库备份在 `pre/`，旧代码和镜像清单为 `previous.tar.gz` 和 `previous.id`。隔离恢复 166，核对权限、业务计数、查询和向量索引，另用样本文件演练配置往返。仅将 `agent-server/.env` 内的 `LLM_MAX_TOKENS` 从 2048 调为 4096。旧值记录在 `previous-budget`，未将密钥复制到发布包。验证时核对真实请求的长度终止原因、长清单完整度、工具读取更正、回顾证据和协商金额口径，管理页「基础设施」展示[各业务用量](../architecture/README.md#模型预算与用量)。

如需退回第二十九阶段，确认无后续部署并等在途任务结束。先核对 `before.sha`、`rehearsed.sha`、`current-app.sha`、当前镜像及配置。在本次目录运行 `python3 env30.py verify` 核对新值，再运行 `python3 env30.py undo` 恢复 2048。按第 6.2 节切换到 `previous.id` 指向的 `7e180a7e28e6`，从 `previous.tar.gz` 还原 `changes` 所列 13 个文件并校验 `old.sha`。无需更改数据库或 Web。核对容器内实际配置、就绪状态、聊天、管理员鉴权及后台监听。重启会重置进程计数和个人密钥票据。

第二十九阶段发布时，网页包含本次反馈改动，`src/components/ui/loading.tsx` 沿用线上 `0c3872658bae` 版本。

第二十九阶段的最终发布目录为 `~/zhijian/releaseP29.7fz5cwh8-r2/`。正式库备份在 `pre/`，Agent 和网页备份分别为 `previous.tar.gz`、`previous-web.tgz`。将备份恢复到隔离库，验证 164 → 166 → 164 → 166，另在隔离目录演练网页切换、压缩响应和回滚。将 [165](../../supabase/migrations/202612200165_advice_feedback_learning.sql) 和 [166](../../supabase/migrations/202612200166_review_evidence.sql) 合成一个事务执行，替换五个函数，未新增表。随后切换 Agent 和网页。验证两名成员的反馈隔离、重复提交和改票、旧接口、暂停期限、关怀与回顾的模型输入，再清理测试账号和关联数据。

如需退回第二十八阶段，先确认没有后续发布，核对该目录的 `before.sha`、`rehearsed.sha`、`web-drill.sha`、`current-app.sha`、线上镜像和网页指向。新网页依赖 165 在提交时同步规则，先执行 `python3 ~/zhijian/publish-web.py rollback assistant28-k67yihgt`。等在途任务完成后按第 6.2 节切回 `previous.id` 指向的镜像（摘要前缀 `f4798917044e`），从 `previous.tar.gz` 恢复 `changes` 列出的五个文件，校验 `old.sha`。在本次目录执行 `reverse.sql` 恢复五个函数，保留已保存的反馈和用户数据。核对 `initial.meta`、PostgREST 权限、行级安全、就绪状态及旧网页反馈写入与同步。

第二十八阶段的备份和演练目录为 `~/zhijian/releaseP28.k67yihgt/`。正式库备份在 `pre/`，Agent 及网页备份分别是 `previous.tar.gz`、`previous-web.tgz`。先在隔离库做 163 → 164 → 163 → 164，检查 [164](../../supabase/migrations/202612200164_chat_source_privacy.sql) 的命中校验和私有依赖，确认统计、分页、撤权、归档及旧接口权限正常。另在隔离目录验证网页切换、回滚、旧资源和压缩响应。依次发布数据库、Agent 和网页。测试账号应验证真实模型是否按要求查询、流式与历史来源是否一致、同空间另一成员是否无法读取消息，并清理临时数据。

第二十八阶段追加修复了模型一次返回多项调用时的执行顺序。最终 Agent 备份与复测目录为 `~/zhijian/releaseP28.k67yihgt-r2/`。在此目录单独备份并演练恢复 164，不重复执行迁移或切换网页。仅回退这次修复时，确认无后续部署并核对该目录中备份、演练记录和当前镜像，按第 6.2 节切回该目录 `previous.id` 指向的 `bb928b5f5c9c`，用该目录的 `previous.tar.gz` 还原 `app/agents/personal_assistant.py` 并核对 `old.sha`。该版本在模型一次返回多个调用时可能中止核对。

如需退回第二十七阶段，先按上段回退追加修复。随后在首发目录 `~/zhijian/releaseP28.k67yihgt/` 从 164 回退到 163。先排除后续部署，核对 `before.sha`、`rehearsed.sha`、`web-drill.sha`、`current-app.sha`、线上镜像及网页指向。执行 `python3 ~/zhijian/publish-web.py rollback 0c3872658bae-r1` 恢复网页。在途聊天结束后按第 6.2 节切回 `previous.id` 中的镜像（摘要前缀 `b885d0ec870c`）。从备份恢复 `changes` 列出的六个原有文件，将新增的 `app/agents/chat_sources.py` 移出代码目录并校验 `old.sha`。在本次发布目录执行 `reverse.sql` 恢复原保存函数，检查 `initial.meta`、授权、就绪状态、后台监听与聊天。回退后旧函数会再次保留命中明细，注意隐私影响。已保存的聊天内容不做重写。

第二十七阶段的数据库备份、旧代码和 161 → 163 → 161 → 163 恢复演练记录位于 `~/zhijian/releaseP27.5vyzo7c2/`。先在同一事务内应用 [162](../../supabase/migrations/202612200162_chat_search.sql) 和 [163](../../supabase/migrations/202612200163_chat_search_lifecycle.sql)。核查旧版读取接口、两个新 RPC 的权限、统计失效触发器和业务数据，等 PostgREST 刷新后再切换镜像。用临时账号核对跨月边界、同日重复情绪、逾期和完成状态、连续翻页、他人记录不可见、重放及清理。隔离回归样例见 [筛选](../../src/test/chat-search.sql)及[续页和失效](../../src/test/chat-search-lifecycle.sql)，均在回滚事务中执行。

从 163 回退到 161 时先确认没有后续部署，核对本次目录的 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途请求结束。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `2909a02373dc`）。从 `previous.tar.gz` 恢复 `changes` 内的四个原有文件，另将本次新增的 `app/agents/chat_filters.py` 和 `app/agents/chat_search.py` 移至代码目录外，核对 `old.sha`。执行本次目录的 `reverse.sql`，检查 `initial.meta`、旧接口、就绪状态和后台监听。回退会清空续页条件并停用统计回答的上下文资格，聊天正文保留。

第二十六阶段的数据库备份、代码包和 158 → 161 → 158 → 161 隔离演练记录位于 `~/zhijian/releaseP26.D4y6Ur2Q/`。先在同一事务内依次应用 [159](../../supabase/migrations/202612200159_care_quiet.sql)、[160](../../supabase/migrations/202612200160_advice_action_context.sql)、[161](../../supabase/migrations/202612200161_chat_item_scope.sql)。核对三项 RPC 的权限、库结构和业务数据后切换 Agent。用临时账号检查限定来源、拒查、跨账号隔离与重放。免打扰和失效票据使用回滚事务验证。关系建议的任务认领与冷却演练只在隔离恢复库执行。禁止在正式库为验收调整全局窗口或认领其他用户的任务。

如需从 161 回退到 158，先确认没有后续部署，校验本次目录的 `before.sha`、`rehearsed.sha`、`current-app.sha` 及运行镜像，等待在途请求和任务结束。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `aa0d69e8ee3a`），从 `previous.tar.gz` 恢复 `changes` 中的六个文件并核对 `old.sha`。再执行本次目录的 `reverse.sql` 恢复三个旧函数，核对 `initial.meta`、API 就绪状态和后台监听。回退会恢复旧版查询和模型输入范围，需重新评估隐私风险。重启会重置进程内统计并使既有个人密钥票据失效。

第二十五阶段的数据库备份、代码包及 155 → 158 → 155 → 158 隔离演练记录位于 `~/zhijian/releaseP25.N7eP2vrW/`。在同一事务内依次应用 [156](../../supabase/migrations/202612200156_long_term_comparisons.sql)、[157](../../supabase/migrations/202612200157_agreement_vector_reuse.sql)、[158](../../supabase/migrations/202612200158_private_delete_work.sql)。核对权限后切换 Agent。用合成数据验证历史更正、提案正文和执行步骤。用双方临时账号切换同一约定的进度，检查旧记忆和旧向量失效、新状态可见、后台票据已处理、嵌入文档增量为零及撤权清理。无稳定标题标记的旧向量首次变更可能需要重新计算。

如需回退 158，先确认没有后续部署，检查 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途任务结束。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `d826e05e9e8b`），从 `previous.tar.gz` 恢复 `changes` 中的五个文件并核对 `old.sha`。执行本次目录下的 `reverse.sql` 恢复三个旧函数，复核 `initial.meta`、就绪接口和后台监听。回退保留用户数据，旧版后续状态变更按原路径重新提取。重启会重置进程内统计并使既有个人密钥票据失效。旧版 SDK 的历史日志可能包含工作流正文，排障时限制日志访问，避免转发原文。

第二十四阶段的备份、发布清单以及 152 → 155 → 152 → 155 隔离演练记录位于 `~/zhijian/releaseP24.ZskVmhCA/`。先按顺序应用迁移 [153](../../supabase/migrations/202612200153_memory_conflicts.sql)、[154](../../supabase/migrations/202612200154_negotiation_recall.sql)、[155](../../supabase/migrations/202612200155_todo_portrait_progress.sql)，核对 PostgREST 和服务角色权限后再切换 Agent。用合成记录验证更正、重复、用户选择替换、撤权和勾选待办。协商实测需在临时空间检查较早的事实已进入当前提案依赖，不能仅靠模型答案判断。

如需回退 155，先核实没有后续部署，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途工作完成。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `f301f3b851dd`）。从 `previous.tar.gz` 恢复 `changes` 中的四个既有文件，移走新增的 `app/memory/negotiation.py`，核对 `old.sha`。执行本次目录下的 `reverse.sql` 恢复旧函数并移除新增 RPC，确认 `initial.meta`、就绪接口和后台监听正常。回退不删除用户已处理的记忆。Agent 重启会重置进程内统计并使旧的个人密钥票据失效。

第二十三阶段的数据库备份、旧代码、镜像清单和 151 → 152 → 151 → 152 隔离演练记录位于 `~/zhijian/releaseP23.chVrXz3V/`。先应用[迁移 152](../../supabase/migrations/202612200152_generation_context.sql)，再切换 Agent。用两个临时账号检查首次提案、投票修改、第二次提案及重复请求。用独立事务验证只有新增待办时的关怀候选、完成后的失效，以及两种复盘的授权和长摘要写入，验证后回滚。不要向真实用户发测试卡。

如需回退 152，先确认没有后续发布，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等在途任务完成。按第 6.2 节切回 `previous.id` 对应的镜像（摘要前缀 `e8a3147ba471`），从 `previous.tar.gz` 恢复 `changes` 列出的六个文件，按 `old.sha` 核对。用本次目录中的 `reverse.sql` 恢复上版两个函数，检查 `grants.sql` 和 `initial.meta`，复核就绪接口与后台监听。Agent 重启会清空进程内用量统计并使旧个人密钥票据失效。

第二十二阶段工具选择更新的备份和隔离恢复演练记录位于 `~/zhijian/releaseP22c.I5D7j8pg/`。回退前核实没有后续发布，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途请求结束。按第 6.2 节切回 `previous.id` 指向的镜像（摘要前缀 `80262f91c6b0`）。从 `previous.tar.gz` 恢复 `app/agents/chat_transport.py` 和 `app/agents/personal_assistant.py`，移走本次新增的 `app/agents/chat_reads.py`，按 `old.sha` 核对。不涉及数据库迁移。重启会清空进程内用量统计并使旧个人密钥票据失效。验证时应在同一线程交替查询两类记录，检查工具轨迹、实际来源依赖、拒查和重复请求。

上次上下文排列更新的备份和隔离恢复演练记录位于 `~/zhijian/releaseP22b.zEWNBq61/`。如需单独回退，先核实没有后续发布，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途请求结束。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `0e6d8ca22695`），从 `previous.tar.gz` 恢复 `changes` 中两个既有文件，按 `old.sha` 校验。无需迁移数据库。重启后重新核对管理员概览的用量计数、工具使用与账号隔离。

第二十二阶段的数据库备份、151 版隔离恢复演练、旧代码和镜像清单位于 `~/zhijian/releaseP22.xdo5YzQ6/`。如需单独回退，先核实没有后续发布，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等待在途请求结束。按第 6.2 节切回 `previous.id` 对应镜像（摘要前缀 `f74cc7aa2327`），从 `previous.tar.gz` 恢复 `changes` 中五个既有文件，移除本次新增的 `app/llm_usage.py`，按 `old.sha` 校验，无需变更数据库。Agent 重启会重置用量计数并使个人密钥票据失效。

检查管理页模型用量时，分别核对平台聊天、个人密钥聊天与其他模型任务。命中率等于已知缓存命中 Token 除以已知命中与未命中 Token 之和。未返回用量、尚未结束及中途失败的调用可能没有完整数据。按当前进程的计数增量估算成本时，应按发生时段和模型对应的[供应商单价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)分别计算命中输入、未命中输入和输出。个人密钥请求单列。不要把近一小时的逻辑调用次数当成实际计费请求数。

第二十一阶段的备份及 150 → 151 → 150 → 151 恢复演练记录位于 `~/zhijian/releaseP21.9U2vqjRn/`。先应用[迁移 151](../../supabase/migrations/202612200151_extend_chat_recall.sql)，确认 PostgREST 已向 `service_role` 提供 `extend_chat_recall`，再切换 Agent。检查公网就绪、超过首批 32 条的召回、实际回答依赖与撤权失效。首批之外的候选依赖已同步且带版本的向量，排查漏召回时同时核对向量同步进度和授权结果。

如需回退 151，先确认没有后续迁移或发布，校验 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，等在途任务完成。按第 6.2 节切回 `previous.id` 中的旧镜像（摘要前缀 `25b58072b7e6`），从 `previous.tar.gz` 恢复 `changes` 列出的四个既有文件，移除本次新增的 `app/memory/relevance.py`，按 `old.sha` 核对，再执行本次目录的 `reverse.sql` 移除新增函数并核对 `initial.meta`。回退后仅在首批候选内搜索。

第二十阶段的首次备份和 148 → 150 → 148 → 150 恢复演练记录位于 `~/zhijian/releaseP20.0QQRcuGQ/`。迁移 149 会清除无法归属到接收人的旧反馈规则，原始投票和建议保留。新旧规则接口不兼容。首次升级时先确认无在途任务，停止旧 Agent，在同一事务中应用 149、150，再启动配套镜像并检查 PostgREST 权限。已升级的环境不要重跑 149。

流式输出修订的备份与 150 版恢复演练位于 `~/zhijian/releaseP20b.gtwKsYw9/`。如需单独回退这次修订，先核实数据库仍为 150，检查 `before.sha`、`rehearsed.sha`、`current-app.sha` 和运行镜像，再按第 6.2 节使用该目录下 `previous.id` 的镜像（摘要前缀 `569a91cd11f1`），从对应的 `previous.tar.gz` 恢复 `changes` 中列出的两个文件。回退后可能在流中短暂显示被拦截编号的前缀。

首次升级的 `reverse.sql` 含旧规则数据，仅适用于切换失败且尚未产生新规则和新动作投递的窗口。不得在已有新数据时直接回退到按空间共享规则的旧库。优先保留接收人隔离并向前修复。备份、逆向脚本和凭据均不得入库。服务重启会使进程内的个人密钥票据失效。

第十九阶段的备份和演练记录位于 `~/zhijian/releaseP19.7QPYrbJN/`。`previous-web.tgz` 保存旧网页，`pre/` 保存数据库备份和恢复演练记录。核对 `before.sha`、`rehearsed.sha`、`published.ok` 和线上版本后，如需撤回本次发布，按第 6.1 节切回 `rt16-yvm2mx9j` 并复核入口和旧资源。数据库和 Agent 无需回退。

**历史记录，仅适用于第十五阶段的版本组合。** 以下两段涉及聊天额度与个人密钥的变更，不适用于当前网页回退。

发布目录 `~/zhijian/releaseP15.CuQixJDc/` 保存数据库备份、恢复演练记录、网页与后台源码备份、校验清单及 `reverse.sql`。如需回退，先备份并核对线上文件、结构指纹 `applied.meta` 和后续依赖。检查 `before.sha`、`layout.sha` 和回退镜像的文件清单，等在途任务结束。网页可切回 `142-lsuhwikj`，Agent 使用 `previous.id` 指向的镜像（摘要前缀 `eba452c1173a`），先移走本次新增的 `app/agents/chat_transport.py` 和 `app/personal_keys.py`，再从 `previous.tar.gz` 恢复 `agent-server/app`、`Dockerfile`、`pyproject.toml` 和 `uv.lock`。

若需回退数据库，在低峰运行逆向脚本，恢复 142 版的 `begin_chat_request`，重新启用原有扣次逻辑。比对 `baseline.meta`，复核账号隔离和聊天请求重放。服务切换会使个人密钥票据失效，旧页面需刷新。

> 安全约定：本文档不存放任何明文密码、API Key、SMTP 授权码或数据库口令；所有敏感配置仅位于服务器 `.env` 与本机 `.env.local`。

---

## 1. 服务器与 SSH 接入

| 项目 | 配置 |
| --- | --- |
| 云厂商 / 地域 | UCloud 香港轻量应用云主机（2 核 4 GB 内存 / 80 GB 磁盘 / 30 Mbps 峰值 / 800 GB 月流量） |
| 连接入口 | 使用 SSH 别名 `zhijian-hk`。需要核对源站地址时，以云主机控制台和当前 DNS 记录为准。 |
| 系统 / 交换分区 | Ubuntu 24.04 LTS，2 GB swap。实时用量见文末检查命令。 |
| SSH 别名 | 本机 `~/.ssh/config` 已配置 `Host zhijian-hk`（用户 `ubuntu`，密钥 `~/.ssh/id_rsa`），VS Code Remote-SSH 可直接连接 `zhijian-hk` |

### 服务器目录布局

```text
/home/ubuntu/zhijian/
├── web/                  # Caddy 固定挂载点，包含 .current、.releases/、.immutable/
├── agent-server/         # openJiuwen 后端源码、Dockerfile、docker-compose.prod.yml、Caddyfile、.env
├── supabase-selfhost/    # 自建 Supabase 编排、.env、volumes/、备份与演练脚本
├── backups/              # 本机备份及 restore-drill.latest，Agent 只读挂载到 /backups
└── publish-web.py        # Web 发布及回退脚本
```

### 运行中的 7 个 Docker 容器

Caddy、Agent 使用 `agent-server_default`，五个 Supabase 服务使用 `supabase-selfhost_default`。跨项目网络 `zhijian-net` 连接 Caddy、Agent、数据库、Auth 和 Kong。PostgREST 与 Realtime 只接入 Supabase 默认网络。

| 容器名 | 作用 |
| --- | --- |
| `zhijian-caddy` | 443/80 HTTPS 自动证书、静态前端、API/DB 反向代理、内网 `:8090` 邮件模板服务 |
| `zhijian-agent-server` | Python 3.12 + `openjiuwen==0.1.22` 后端与后台自治调度器（监听 `8000`） |
| `zhijian-sb-db` | PostgreSQL 15.8 + `pgvector` 主库 |
| `zhijian-sb-auth` | GoTrue v2.170.0 邮箱认证与 6 位 OTP 验证码服务 |
| `zhijian-sb-rest` | PostgREST v12.2.8 REST / RPC 接口 |
| `realtime-dev.supabase-realtime` | Realtime v2.34.47 WebSocket 实时推送 |
| `zhijian-sb-kong` | Kong 2.8.1 Supabase 统一 API 网关 |

---

## 2. 域名与 Caddy

### 域名和接入路径

域名在腾讯云注册，权威 DNS 为 `crystal.ns.cloudflare.com` 和 `sid.ns.cloudflare.com`。Cloudflare 仅负责域名解析，HTTP 与 HTTPS 流量直接到达香港 Caddy。保持腾讯云的 DNS 服务器设置不变，无需在 DNSPod 重复建立记录。

| 记录 | 域名 | Cloudflare 状态 | Caddy 处理方式 |
| --- | --- | --- | --- |
| `@` | `zhijianapp.online` | 仅 DNS | 自动 HTTPS，提供 Web 静态文件与 SPA 入口 |
| `www` | `www.zhijianapp.online` | 仅 DNS | 301 跳转至主域名，保留路径和查询参数 |
| `api` | `api.zhijianapp.online` | 仅 DNS | 反向代理到 Agent，支持 SSE |
| `db` | `db.zhijianapp.online` | 仅 DNS | 反向代理到 Kong，支持 Auth、REST 与 Realtime |

### 变更和回退

- 直连时由 Caddy 提供证书、HTTPS 跳转和静态文件响应。确保源站 80/443 可达。Cloudflare 的边缘缓存、跳转规则和代理层防护不参与这四个域名的流量。
- 2026-12-14 关停主站和 `www` 的代理后，解析过渡期出现新旧地址混用。稳定后，同一大陆 Wi-Fi 跳过本机代理，按正常域名冷启动 10 次，登录框均在 15 秒内出现，中位 1.95 秒。切换前同一检查完成 6/10。该样本不代表其他运营商和移动网络。
- 如果要恢复 CDN，先核对源站证书、代理加密模式及缓存规则。仅将主站和 `www` 切到已代理，使用 `Full (strict)`，继续保持 `api` 和 `db` 直连。待解析稳定后复测登录框、主图、旧标签页懒加载与跳转。

### Caddy 缓存与路由策略（[agent-server/Caddyfile](../../agent-server/Caddyfile)）

- `/assets/*`：Vite 哈希资源从跨版本目录读取，成功响应带 `public, max-age=31536000, immutable`。缺失的哈希文件返回 `404` 和 `no-store`。非哈希资源与图标从当前版本读取，缓存 600 秒。
- 其他 SPA 路由由 Caddy 在文件不存在时回退到 `/index.html`，入口使用 `Cache-Control: no-cache`，新请求需要重新验证。
- `api` 和 `db` 反向代理设 `flush_interval -1`，验收时分别检查 SSE 流式响应和 Realtime 订阅。
- [Realtime 容量与回退](../../infra/supabase-selfhost/README.md#实时连接容量)单独管理，已初始化的租户上限为 320 个连接。第 144 号迁移将发布表从 `relationship_members` 换为 `membership_signals`。第 145 号迁移移除未使用的投票、心意卡回复和关系建议实时发布，保留原有查询。切换后通知用户刷新旧页面，旧客户端仍可按权限查询成员，但须升级才能接收新的成员通知。回退容量或网页时保持成员原表退出发布，禁止为兼容旧版重新广播成员删除主键。用两个账号实测加入、退出、双方通知、断线期间补读及恢复后推送。

---

## 3. 邮件 SMTP 与 6 位 OTP 验证码模板

- **发信服务**使用腾讯企业邮 SMTP 和 SSL 465。发送地址、名称和凭据由 `~/zhijian/supabase-selfhost/.env` 的 `SMTP_ADMIN_EMAIL`、`SMTP_SENDER_NAME`、`SMTP_USER`、`SMTP_PASS` 提供。
- **模板文件**：位于 [infra/supabase-selfhost/volumes/auth-templates](../../infra/supabase-selfhost/volumes/auth-templates)（`confirmation.html` 与 `recovery.html`），采用 Mango 6 位中文验证码样式，通过 `zhijian-caddy` 内网 `:8090` 端口提供给 `zhijian-sb-auth` 读取。
- 注册与密码重置都使用 6 位 OTP。模板可读取只证明内网服务可用，实际送达、有效期和回调分别验证。

---

## 4. 服务器网络调优（持久化）

香港服务器的 `eth0` MTU 为 1452。以下设置用于降低大包传输和拥塞引起的影响，跨网表现仍需从客户端测量。

- `/etc/sysctl.d/99-zhijian-net.conf`：`net.core.default_qdisc = fq`、`net.ipv4.tcp_congestion_control = bbr`、`net.ipv4.tcp_mtu_probing = 1`。
- `/etc/systemd/system/zhijian-net-tune.service` 在启动时配置 `fq` 队列和 TCP MSS 调整。排障时分别检查服务状态和实际接口参数。

---

## 5. 数据库自动备份

- 备份脚本：[infra/supabase-selfhost/scripts/backup-db.sh](../../infra/supabase-selfhost/scripts/backup-db.sh)
- 服务器按香港时间每日 19:30 执行脚本。默认写入 `~/zhijian/backups/`，Agent 通过只读挂载 `/backups` 读取状态。脚本先用 `pg_restore --file=/dev/null` 校验 custom archive，默认保留最新 7 份已校验归档。`BACKUP_KEEP` 可设为 2 至 9999，手动备份也计入份数。额外回退点应单独保留。
- 手动立即备份：

```bash
ssh zhijian-hk "bash ~/zhijian/supabase-selfhost/scripts/backup-db.sh"
```

备份包含认证、业务和向量数据、ACL、RLS 与 publication。全局角色配置由同版本 Supabase 镜像与环境另行初始化。脚本支持用 `BACKUP_OFFSITE_DIR` 和 `BACKUP_AGE_RECIPIENT` 写出加密副本，两项须同时配置，私钥留在恢复端。只有在独立存储上核实副本并完成异机解密恢复，才可确认异机恢复能力。当前仅有同机隔离恢复的验收依据。

在独立运维机先解密归档，再用 [隔离恢复脚本](../../infra/supabase-selfhost/scripts/restore-drill.sh) 演练。脚本启动无网络的临时容器，检查 Auth、RLS、授权、Realtime publication 和向量索引，结束后移除临时容器。Supabase 自带的 `issue_*` 事件触发器和一项 GraphQL 包装函数授权由服务栈初始化管理。保存归档时间、恢复耗时和验证结果。恢复窗口还需在隔离服务栈验证登录、Realtime 订阅与向量查询。

```bash
bash infra/supabase-selfhost/scripts/restore-drill.sh /secure/zhijian-pg-example.dump
```

设置 `RESTORE_REPORT_DIR` 后，脚本成功时生成 `restore-drill.latest`。把回执放入宿主机 `~/zhijian/backups/`，管理台分别显示最近本机归档与演练成功的归档。旧版 `personal_items.next_occurrence_id` 和新版 `next_occurrence_generated` 两列须恰有一列存在。脚本还用合成身份检查列权限、行级隔离和向量运算。备份失败或演练回执超过 30 天时脚本写入系统日志 `zhijian-backup`。看板将超过 30 小时的本机归档标为过期。

---

## 6. 日常发版与运维命令

### 发布顺序与兼容性

1. 记录当前 Web 链接目标、运行中的 Agent 镜像 ID、数据库已应用迁移和拟发布的提交。核对[迁移目录](../../supabase/migrations)与[现行结构](../architecture/README.md#数据库结构与迁移)。[101 版清单](RELEASE_101.json)仅作历史追溯。
2. 涉及数据库时，先生成并校验备份，在恢复副本中按文件名顺序演练待执行迁移。核对数据保留条件、权限、受影响 RPC 和[并发测试](../../supabase/tests/README.md)。迁移若因旧数据不满足条件而停止，先核对数据归属与迁移方案，不能跳过检查。
3. 在隔离环境验证目标镜像、网页构建和数据库组合。变更 RPC 签名、删除表或停用旧操作时，核对旧网页标签页、已分发 APK 和后台任务是否仍会调用旧接口。存在不兼容时先安排停写或维护窗口。
4. 在兼容窗口只应用尚未执行的迁移。事务成功提交后执行 `NOTIFY pgrst, 'reload schema';`，核对目标 RPC，再切换已验证的 Agent 镜像和 Web 版本。单独发布某一组件时只执行相应步骤。
5. 核对就绪检查、登录页、关键双账号流程与测试数据清理结果。记录实际版本、备份和验收边界。应用回退不会撤销数据库迁移，存在新写入时先在隔离副本核对恢复影响。

### 6.1 前端版本切换与回滚

`~/zhijian/web` 是 Caddy 的固定挂载点。发布脚本先校验上传的版本和 Vite manifest，再原子替换 `.current` 链接。所有版本的 Vite 哈希资源保存在 `.immutable/assets/`，旧标签页和回滚都能继续加载。脚本保留历史版本和哈希文件，发版时可用 `du -sh ~/zhijian/web/{.releases,.immutable}` 查看占用。

[发布脚本](../../scripts/publish-web.py)在 Linux 上为至少 1 KiB 的哈希 JS、CSS 生成更小的 gzip 副本，安装 Python `brotli` 后也生成 Brotli 副本。旧副本解压后与原文件一致才复用。Caddy 按 `Accept-Encoding` 协商并保留原文件回退。换机时运行 `python3 -m unittest discover -s scripts/tests`，用 `br`、`gzip`、`identity` 分别验收同一资源的响应、缓存头和解压内容。

**首次初始化旧站点**。仅限尚未设置 `.current` 的旧环境。当前香港站已完成初始化，日常发布直接使用下一段。首次迁移时先执行 `bootstrap legacy`，确认 `.current` 和 `.immutable/assets/` 已就位，再部署新的 Caddy 路由。

```powershell
scp scripts/publish-web.py zhijian-hk:~/zhijian/publish-web.py
if ($LASTEXITCODE -ne 0) { throw '发布脚本上传失败' }
ssh zhijian-hk 'python3 ~/zhijian/publish-web.py bootstrap legacy'
if ($LASTEXITCODE -ne 0) { throw '现有版本初始化失败' }
scp agent-server/Caddyfile zhijian-hk:~/zhijian/agent-server/Caddyfile
if ($LASTEXITCODE -ne 0) { throw 'Caddy 配置上传失败' }
ssh zhijian-hk 'docker exec zhijian-caddy caddy validate --config /etc/caddy/Caddyfile && docker exec zhijian-caddy caddy reload --config /etc/caddy/Caddyfile'
```

> 说明：`bootstrap` 会保留 `~/zhijian/web` 根目录原有的旧 `index.html`/`assets/` 作为兜底，新 Caddyfile 生效后所有流量只读取 `.current` 与 `.immutable`；待连续稳定发版后再按需清理旧散落文件即可。

构建时由 [图片处理脚本](../../scripts/responsive-images.ts) 使用开发依赖 `sharp` 生成带指纹的登录主图、标志与头像缩略图。构建机应安装对应平台依赖。发布前检查移动端和高分屏的预载图与实际选图一致，保留旧资源供已打开的页面访问。

**日常发布**。在已审核的提交上构建。发布编号含 Git 提交号，同一提交重发时调整 `r1` 后缀。`vite.config.ts` 会在 `build` 阶段强制校验 `VITE_SUPABASE_URL`、`VITE_SUPABASE_PUBLISHABLE_KEY`、`VITE_AGENT_SERVER_URL` 与 `VITE_PUBLIC_WEB_URL`，干净检出或 CI 构建前需先提供 `.env` 或对应环境变量。

```powershell
New-Item -ItemType Directory -Force "$PWD\.tmp-build\esbuild-tmp" | Out-Null
$env:TEMP = "$PWD\.tmp-build\esbuild-tmp"; $env:TMP = $env:TEMP
$release = "$(git rev-parse --short=12 HEAD)-r1"
npm run build -- --manifest
if ($LASTEXITCODE -ne 0) { throw 'Web 构建失败' }
$staging = (ssh zhijian-hk 'mktemp -d ~/zhijian/.web-incoming.XXXXXXXX').Trim()
if ($LASTEXITCODE -ne 0 -or $staging -notmatch '^/[\w./-]+/\.web-incoming\.[A-Za-z0-9]+$') { throw '未能创建上传目录' }
scp -r dist "zhijian-hk:${staging}/"
if ($LASTEXITCODE -ne 0) { throw '构建产物上传失败' }
ssh zhijian-hk "python3 ~/zhijian/publish-web.py publish '$release' '$staging/dist' && rm -rf -- '$staging'"
```

日常切换无需重载 Caddy。发布前用下面第一条命令记录旧目标。发布后核对新目标和入口，再从旧标签页打开尚未加载的路由。需要回退时，先确认旧版本与现有数据库、Agent 兼容，再使用记录中的发布目录名。

```powershell
ssh zhijian-hk 'readlink ~/zhijian/web/.current'
# 仅在确认回退时执行，替换为已核验的旧发布编号
# ssh zhijian-hk 'python3 ~/zhijian/publish-web.py rollback PREVIOUS_RELEASE_ID'
```

### 6.2 `agent-server` 后端发版

从与目标提交一致的构建目录生成候选镜像。前端使用 `npm ci`，后端使用 `uv sync --locked`。在隔离库和独立端口完成验证后，确保香港服务器上有同一镜像 ID、匹配的[生产编排](../../agent-server/docker-compose.prod.yml)和[切换脚本](../../agent-server/scripts/deploy-verified.sh)。记录切换前的运行镜像。

下面的命令在香港服务器上执行，`VERIFIED_IMAGE_ID` 为本轮已验证的完整镜像 ID。

```bash
cd ~/zhijian/agent-server || exit 1
docker inspect --format '{{.Image}}' zhijian-agent-server
bash scripts/deploy-verified.sh "${VERIFIED_IMAGE_ID:?请先设置已验证的镜像 ID}" || exit 1
docker inspect --format '{{.Image}}' zhijian-agent-server
```

切换脚本使用生产 Compose 项目，检查镜像、端口、网络和就绪状态。新镜像检查失败会尝试恢复上一镜像，需核对最终结果。Caddy 镜像或配置变更单独验证。依赖与测试范围以[项目工作流](../../.github/workflows/ci.yml)为准。

### 6.3 运维看板（`/admin`）

- 看板地址：`https://api.zhijianapp.online/admin`（零额外容器，直接由 `agent-server` 提供）。
- 管理接口校验 `X-Admin-Secret` 与 `ADMIN_DASHBOARD_SECRET`。正文预览默认关闭，另受 `ADMIN_ALLOW_CONTENT_PREVIEW` 与请求参数控制。内部调度入口 `/v1/internal/workers/run` 使用不同的 `X-Worker-Secret`。
- 运行总览每分钟分别读取 `/ready` 和监控快照。刷新失败时显示上一次成功时间，统计连接不可用时将相关数据标为待确认。生产 Compose 默认显示「香港生产」，可通过 `ADMIN_ENVIRONMENT_LABEL` 配置。
- 基础设施页统计单进程最近 60 秒的 Agent 业务请求，排除预检、运维和内部任务。P95 取窗口内最近 4096 个完整响应，流式回复算至结束。HTTP 错误、中途断开与流内模型错误需结合对话指标看。前端直连 PostgREST 和 Realtime 的流量不计入该数值。
- 前台 AI 每进程默认共用 8 个执行位，平台和个人队列各有 16 个常规等待位，分别由 `FOREGROUND_AI_CONCURRENCY` 和 `FOREGROUND_AI_QUEUE_LIMIT` 控制。私人助手最多等待 21 秒（`CHAT_QUEUE_WAIT_SECONDS`）。排队满 12 秒时，若本队列没有新请求取得执行位，则提前返回繁忙。其他前台任务默认等 2 秒（`FOREGROUND_AI_WAIT_SECONDS`）。队列上限或等待时间为 0 时不排队。
- `PLATFORM_CHAT_BURST_LIMIT` 允许平台聊天临时增加最多 8 个等待位，设为 0 可单独关闭。仅在个人队列无人等待、平台近期已快速保存整批新回答时启用，不增加模型并发。默认按三批分摊 21 秒，最近 8 次平台聊天都须在过去 7 秒内释放执行位且各自占用不超过 7 秒。失败、回放和取消均不计为成功。模型突然变慢仍可能超时。将该配置设为 0、聊天等待改回 12 秒可恢复原排队策略。
- 监控的 `queue_limit` 是含临时位置的总上限，默认 40。`burst_queued` 是进入临时位置的累计请求数，`reserved` 是已获分配、尚未开始执行的数量。峰值、拒绝及超时数在进程重启后重置。增加进程会同步扩大总预算，调整前先检查模型配额、实际耗时和数据库连接余量。
- 管理台分别显示远程认证和前台 AI 实际排队的 P95，按进程保留近一小时各自最近 4096 个样本。认证计入重试，不含缓存命中和合并等待者。排队包括等待超时，跳过直接获准、立即拒绝和取消。无样本时显示“暂无样本”。模型生成和提交耗时另计。
- 134 起，`worker_due()` 约每 40 秒检查全部任务，其间仅查询 `memory_worker_due()` 的共享提取和向量标记。空闲间隔约 10 秒，有任务时约 2 秒。检查失败后等待 40 秒再试。提取或向量处理抛出异常时，只延迟失败的通道。任务自身的租约与重试限制保持有效。
- 迁移 135 后，[队列监听器](../../agent-server/app/workers/memory_wake.py)通过 `DATABASE_URL` 独占一个 PostgreSQL 会话，应用名为 `zhijian-memory-wake`。数据库支持直连且启用后台任务时，`MEMORY_WAKE_ENABLED` 默认开启。使用事务连接池时设为 `false` 并重建 Agent，继续按原周期轮询。监听不可用不会阻断启动。失联后按 2 至 60 秒间隔退避重连，重新订阅后检查积压。每分钟检查一次连接。通知仅打断空闲等待。每 250 毫秒新到至少 5 条通知时，调度器继续为密集写入让出时间，累计最多 3 秒且不推迟原定轮询。
- `/v1/admin/overview` 的 `scheduler.memoryWake` 报告当前监听状态及进程累计通知、提前检查和断开或连接失败次数。管理台显示监听状态和前两项计数。一次事务可合并通知，忙时通知由正常扫描覆盖，重连也能触发提前检查。通知数不等于任务数。持续显示仅定时轮询时，核对后台开关、直连配置、迁移 135 触发器和监听会话。通知队列使用率达到 50% 后跳过新提示，排查长事务并核对到期任务等待时间。
- [向量请求统计](../../agent-server/app/embedding.py)见管理台及 `/v1/admin/overview` 的 `embeddingCalls`。观察近 60 秒的 `requestsLast60s` 和 `rateLimitedLast60s` 以及启动以来的请求、429、重试、冷却拦截和失败次数。每个 Agent 进程独立计数，重启归零。请求数包含重试，冷却拦截单列。文档请求平均条数为 `documents / (requests - queries)`，仅在分母大于零时计算。队列确认次数不能代替请求数。
- 遇到 429 时，同一嵌入实例按服务端提示冷却，缺省 0.5 秒。查询失败可回退到授权范围内的词法检索。文档请求遇到短时限流、408、5xx 或连接失败最多再试一次。提示超过 1 秒、客户端超时或无效向量不立即重试。重试排队和冷却合计最多 2 秒，发出后的网络超时另计。失败时不确认向量变更，等待租约到期后重领。排障时同时核对共享任务到期至领取、记忆生成至向量入库的耗时和最老到期任务等待时间。
- 136 起，仅后台服务角色可调用 `process_shared_extraction()`。一次事务处理一条共享事实，或跳过一页失效事件。返回 `done`、`failed`、`skipped` 或空值。每满三次暂停约 15 毫秒，单轮仍受 45 秒预算限制。数据异常由数据库回滚部分写入并记入原有重试流程。锁或连接异常由调度器退避，避免直接重放结果未知的写请求。
- 137 起，`claim_vector_changes` 和 `verify_confirmed_memory_versions` 各自在当前语句内使用 `private.valid_vector_roots`。同批重复来源只解析一次当前授权，每条来源分别核对版本和快照。不同表的同一 ID 分别处理。领取后的授权结果不带入写回，写回仍先取得共享锁。同一事务再次调用也要重新检查。独立的共享文本入口继续执行授权校验。
- 138 起，`memory_consent_after` 在原事务锁内分批处理直接关联和授权快照失配的记忆。`private.invalidate_consent_memories` 仅供内部使用。上下文按类型和 ID 去重，已禁用的节点仍继续向下遍历。审计、比较依赖、剩余来源重排、向量删除和清理任务仍在原事务中触发。重度账号撤权期间，其他账号的聊天和向量校验仍可能短暂等待。
- 139 起，`personal_memory_state` 仅在 `p_count` 为真时调用 `private.personal_portrait_count`。对个人事项和私密笔记逐条检查版本、删除、授权起点和屏蔽状态后，才按同一账号、来源表、空间和遗忘版本复用当前授权。新加来源级权限条件时，须同步复核分组条件并对照 `memory_unit_valid` 回归。含比较依赖的画像每批最多 64 条，使用 `private.valid_vector_roots` 复核。授权结果不跨查询保留。
- 140 起，广场发帖与评论分别限制为每人每 60 秒 2 帖和 5 评。同一账号同类请求串行，不同账号仍可并行。同一帖的互动计数继续受帖子行锁保护。检查并发行为可运行 [PostgreSQL 并发测试](../../scripts/test-p4-postgres.mjs)。
- 141 起，私人助手区分日常和长回顾请求，详见[历史窗口](../architecture/README.md#私人助手的长会话)。镜像须包含校验通过的 `cl100k_base` 词表。离线验收要验证首次加载、实际发往模型的内容和早期来源失效处理。管理台 `chatTimings` 区分模型首次输出、用户收到正文和整轮耗时，含可撤权历史的正文会等提交成功后交付。
- 143 起，票据仅适用于当前单进程部署。重启后需重新连接。扩为多进程前须解决票据和排队状态的进程归属。不得记录密钥、请求体或加密票据。验证个人账号隔离、过期、断开、排队取消、模型失败无自动切换和旧客户端平台聊天。升级 SDK 时须重新校验发送给模型的历史内容和密钥不进入共享连接池。
- 142 起，先迁移数据库并确认 PostgREST 已刷新，再发布服务和网页。用登录账号核对 `export_personal_memory_page` 的多页结果，用服务角色检查 `prune_chat_backlog`。观察到期未完成的注销请求、历史表清理耗时和停用消息积压。详见[数据导出、删除与回收](../architecture/README.md#数据导出删除与回收)。
- 147 先升级数据库，确认 PostgREST 能识别 `prune_retention_backlog`，再切换 Agent。回退时先恢复旧 Agent。该 RPC 只允许服务角色调用，执行会提交符合原保留条件的数据清理。验收用恢复库或隔离库模拟过期、锁定和重试，核查运行中的任务、保留期边界、聊天重放键与授权游标。定时维护结果中的 `extra_retention_changes` 仅统计追加批次的变更次数。同一行清除令牌后又被删除会计两次。返回 0 也可能有锁定的记录，排查时同时查看最老到期记录和下一轮的剩余量。
- 管理台概览按表合并业务计数。趋势图按北京时间的自然日汇总，覆盖今天和此前 6、13 或 29 天，空日补零。业务概览的最近 7 天和 24 小时仍使用滚动窗口。备忘搜索的纯汉字关键词使用 `LIKE`，其他关键词继续使用 `ILIKE`，保留转义、账号过滤和分页游标。
- 有效同意记录按每位相关成员查找一次，此优化也适用于其他调用同一来源授权函数的路径。调整授权规则时，请同时检查单条与批量校验，运行 `query-efficiency.test.ts` 和 `memory-queue-work.test.ts`，覆盖共享依赖、过期版本、撤权、重复来源与私有函数权限。
- 人工导入或修复依赖时，先检查提案与约定之间的引用方向。若协商结果引用过某条记忆，再将协商结果挂回该记忆的来源，授权校验会在记忆和协商上下文间递归，可能耗尽数据库调用栈。比较依赖内部的环检测无法覆盖这种跨表回路。
- `private.memory_outbox_sweep` 在扫描期间保存一个游标，正常扫到本轮末尾后删除。扫描进度和授权有效性分开判断。领取、读取上下文及提交时仍独立复核。上线时补充扫描每 60 分钟检查至多 32 条待处理记录，任务领取单独按到期状态调度。若记录长期延后，补充扫描可能跨多个周期。排查积压时需同时看待处理数量和最早等待时间，单次维护耗时无法代表整批完成时间。
- 到期向量变更只统计已到 `available_at` 的记录，等待时长自可领取时间起算。无完整读取权限时显示不可用。旧版应用撤回前保持 128 和 129 的只读接口可用，避免已打开的新版页面失去数据源。
- 看板提示当前前台 AI 排队，以及 PostgreSQL 客户端连接占用达到扣除超级用户预留后上限的 85% 的情况。活跃连接统计排除本次监控查询，同时显示等锁数量。
- 资源使用率达到 85%、备份超过 30 小时或调度心跳和队列等待达到两个调度间隔时进入关注清单。模型失败率在近一小时至少记录 10 次调用、至少失败 3 次且失败率达到 10% 时提示。DeepSeek 余额单独显示，数据通常缓存 5 分钟。
- 任务页默认显示待处理和失败任务。预览只读取数据，实际执行单独确认。记忆与向量任务也会处理已到期的账号注销。用户、空间、记忆及业务趋势可在业务数据区查看。

### 6.4 线上健康与直连验收

- `/health` 反映 Agent 进程存活，同时返回配置摘要。
- `/ready` 同时探测 Supabase Auth、PostgREST 的实际表读取，以及使用 `MEMORY_VECTOR_BACKEND=pgvector` 时的向量库。依赖不可用返回 `503` 和分项状态，单项超时 2 秒，进程内复用检查结果 5 秒。模型和 Embedding 配置可在 `/health` 查看。
- 生产 Compose 用 `/ready` 标记 Agent 容器健康。Caddy 随容器启动，可继续提供前端和邮件模板。
- **排障注意**：
  - 若 `agent-server` 启动瞬间因 PostgreSQL 短暂抖动导致 `DualDomainMemoryService.initialize()` 失败，`/ready` 的 `pgvector` 会保持 `unavailable`（容器标记 `unhealthy`）而非静默放行，确认数据库恢复后执行 `docker compose -f docker-compose.prod.yml restart agent-server` 即可恢复。
  - 后端 Supabase HTTP 桥接层采用 **fail-closed 重试策略**：仅对 `GET/HEAD` 与显式只读白名单 RPC 允许发送后重试；对带副作用的写 RPC，仅在建立连接前失败（`ConnectError`/`ConnectTimeout`/`PoolTimeout`）时重试，发送后若遇超时或 `502/503/504` 不重放，直接返回 `502 UPSTREAM_WRITE_UNCERTAIN` 避免重复写入。
  - `HTTP 200` 只能证明收到响应头。应同时验证浏览器能显示登录框、主图和样式，必要时记录 DNS 结果、握手、首字节及下载完成时间。测试本机开启 VPN 时，单独记录测试流量实际走的出口。

```powershell
# 在 Windows 上使用系统 DNS，检查主站、www、api、db 的实际地址
foreach ($name in 'zhijianapp.online','www.zhijianapp.online','api.zhijianapp.online','db.zhijianapp.online') {
  Resolve-DnsName -Name $name -Type A -DnsOnly | Select-Object Name, IPAddress, TTL
}
# 只对本次请求跳过 HTTP 代理，不改系统配置。预期主站 200，www 301 跳回主站
curl.exe -q --noproxy '*' --max-time 15 -sS -D - -o NUL https://zhijianapp.online/
curl.exe -q --noproxy '*' --max-time 15 -sS -D - -o NUL https://www.zhijianapp.online/
# agent-server 健康检查
curl.exe -q --noproxy '*' --max-time 15 -sS https://api.zhijianapp.online/health
curl.exe -q --noproxy '*' --max-time 15 -si https://api.zhijianapp.online/ready
# 自建 Supabase Auth 健康检查
curl.exe -q --noproxy '*' --max-time 15 -sS https://db.zhijianapp.online/auth/v1/health
# 服务器容器与资源状态
ssh zhijian-hk "free -h && df -h / && docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'"
```

**验收范围。** 主站和 `www` 应解析到预期源站，响应中不应出现 Cloudflare 代理标记。解析切换期间按实际连接地址单独统计。页面加载成功后，用专用测试账号检查空间成员与笔记隔离、同意后撤权、旧请求重放、约定确认、流式回复、断线重连和实时提醒。退出时先清理测试业务数据，再删除测试账号，并核对残留。Android 验收见[设备检查](ANDROID_APK.md#设备验收)。
