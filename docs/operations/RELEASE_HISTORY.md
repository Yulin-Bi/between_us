# 知间 · 历史发布记录（第 15–32 阶段）

本页从[运维手册](DEPLOYMENT_AND_OPS.md)归档，保存第 15 至 32 阶段的发布记录与当时的回退步骤。每段回退说明都以“确认没有后续发布”为前提；除最新一段外，以下回退步骤均已失效，仅作追溯。当前线上版本和回退入口以运维手册为准。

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

