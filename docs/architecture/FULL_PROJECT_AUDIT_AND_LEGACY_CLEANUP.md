# 知间 · 全项目四维深度审计与旧兼容清理报告

> **审计基线**：`main @ cc9f0f5702f4`（2026-12-24 检出，含前序六阶段自主决策改造与待办确认卡片上线）。  
> **审计方法**：并行调度 5 个只读审计模块，全量覆盖：
> 1. 前端核心、助手、协商、心意卡与空间（`src/app/`, `src/lib/`, `src/components/`, `src/features/{assistant,negotiation,cards,spaces}`）
> 2. 前端个人生活、记忆、复盘、广场、账号与引导（`src/features/{auth,insights,memo,memory,notes,plaza,reviews,demo}`）
> 3. AI 引擎、记忆层与护栏（`agent-server/app/{agents,memory,rails,llm*.py}`）
> 4. 后端路由、权限、管理台与后台调度（`agent-server/app/{main,auth,admin,admin_ui.html,foreground_ai,personal_keys,*metrics,config,workers}`）
> 5. 数据库 178 份迁移、运维与脚本（`supabase/migrations/0001..0178`, `scripts/`, `infra/supabase-selfhost/`）
>
> **本次范围声明**：本次为全量只读审计 + 分功能固定评测集建设 + 离线模拟模型验证，**未修改任何生产业务代码或迁移文件**；所有拟改方案在文末按批次列出，待确认后逐批执行。

---

## 总览结论

| 审计维度 | 核心判断 | 关键数字与最高优先级发现 |
|---|---|---|
| **1. 功能与体验设计是否合理** | 主干隐私与产品定位扎实，但存在若干直接伤用户体验、甚至让核心流程卡顿/丢数据的设计缺陷 | 识别出 **7 个 P0 核心体验/设计缺陷**（协商第 4 步隐藏提案详情、心意卡报错吞数据、情绪海隐私心智错位+“不再记忆”无法恢复、记忆冲突替换盲审、99% 对话真实流式失效、跨人建议“正则+LLM查4条静态模板”错位、3 处已定位代码 Bug）及 **16 个 P1 问题** |
| **2. 使用 API 的功能是否需要固定评测集** | **需要，且应按功能拆分小而精的固定集**，而非堆砌百题脑筋急转弯 | 全项目共 **8 个 LLM/Embedding API 驱动核心功能 + 2 个外部健康探测**。已建立 `agent-server/evals/features/`（**8 个分模块评测集 + 1 份索引，共 69 个贴近真实场景的用例**）及全离线模拟模型套件 `test_feature_eval_suites.py`（实跑 **70 passed + 4 strict xfailed 实证探针，0 实时 API 消耗**） |
| **3. 是否还有很多不标准的防御性工程** | **是**，且呈现“前后端 + SQL 三层重复写中文正则”特征 | 在明确保留账号/空间 RLS、BYOK 分片票据、确认卡片、防泄露与幂等乐观锁等**程序硬边界**前提下，定位出 **20+ 处过度/脆弱防御**，其中 **4 处已用严格 `xfail` 用例现场复现**（含“协商原文有逗号就被清掉诉求”、“私密原因同句逗号把公开邀请拖进黑名单”、“查和伴侣有关的备忘被误拦截”、“别记住+忘掉旧记忆冲突”） |
| **4. 是否有很多旧的兼容设计** | **非常多**，历史阶段叠加导致维护成本与心智负担极高 | 当前处于开发阶段、**明确不做旧客户端兼容**。全仓盘点出：**数据库** 3 个旧重载 + 18 个废弃/僵尸 `public` RPC + 9 个孤儿 `private` 函数 + 36 层“套娃”重命名包装 + 13 份运行期自改源码迁移；**后端** 3 个旧接口 + 未使用的 `openjiuwen.LongTermMemory` + 25+ 未渲染监控字段；**前端** 空目录与 14+ 死组件/旧路由；**脚本** 含旧云端项目硬编码的预览脚本与已退役迁移测试 |

---

## 一、功能与体验设计合理性评估

以下按“是否更好用、体验是否自然、隐私与业务心智是否一致”分级梳理。

### 1.1 P0：核心体验缺陷、数据丢失风险与架构错位

1. **协商第 4 步（决定页）隐藏了提案详情，用户盲目点“愿意”**
   - **位置**：`src/features/negotiation/pages.tsx:1199-1261`
   - **现象**：当协商进入 `ready_for_vote` / `proposal_ready` 状态，`stepForStatus` 直接把用户落在第 4 步“决定”，但该步仅渲染 `p.title` 与“愿意 / 想调整”按钮；完整的提案正文（`description`）、执行步骤（`tasks_json`）和公开理由（`rationale_public`）都留在第 3 步。
   - **影响**：用户如果不主动回退第 3 步，根本看不到要同意的具体方案。
   - **建议**：在第 4 步合并展示完整提案摘要与步骤（或直接合并第 3/4 步为“查看并决定”）。

2. **心意卡发送/回复/调整失败时吞掉错误并丢失用户输入**
   - **位置**：`src/features/cards/page.tsx:201-239`
   - **现象**：`act()` 内部吞掉异常后仅显示泛化提示，回复失败时依然清空输入框；“提出调整”或“重新发出”失败时依然执行 `closeDetailModal()`，直接销毁用户写好的长文。
   - **建议**：仅在服务端明确返回成功后再清空草稿或关闭弹窗，并展示真实错误原因。

3. **隐私心智错位 + “不再记忆”不可逆（核心页面未挂载）**
   - **位置**：`src/features/auth/pages.tsx:28-62`、`src/features/memory/ai-settings.tsx:20, 32-39`、`src/features/memory/suppressed-sources.tsx`（95 行，全仓 0 处 import）
   - **现象**：
     - 登录引导页明确告诉用户“空间情绪海仅自己可见”，但 `ai-settings.tsx` 对所有双人空间**默认开启**跨人关系建议（opt-out），虽然后端做了严格脱敏，但用户心理预期与默认授权开关不一致。
     - 记忆详情页允许用户点击“不再记忆”屏蔽某条来源，但对应的恢复管理组件 `suppressed-sources.tsx` 从未被挂载到任何路由，用户一旦误点永久无界面可恢复。
     - 隐私数据导出（`export_my_data`）未涵盖广场帖子、漂流瓶、共享记忆、心意卡、建议反馈与个人资料。
   - **建议**：双人空间关系建议改为更清晰的显式告知/确认，挂载 `suppressed-sources.tsx` 到记忆设置页，并补齐导出覆盖范围说明。

4. **长期记忆冲突替换盲审 & 共享记忆缺乏单条治理能力**
   - **位置**：`src/features/memory/detail-page.tsx:297-319`
   - **现象**：
     - 记忆提炼触发 `conflicting` 冲突替换时，前端展示“替换旧分析”按钮，却**没有展示被替换的旧记忆原文**（接口仅携带 `related_memory` UUID），用户无法判断新旧差异。
     - 共享记忆列表只有“确认（`confirm`）”，没有任何单条拒绝、修正、归档或撤权入口（SQL `manage_shared_memory` 也仅支持 `'confirm'`）。
   - **建议**：在冲突卡片中并排展示“旧记忆 → 新候选”对照；为共享记忆补齐单条撤回/归档动作。

5. **私人助手在 ~99% 的真实对话中关闭了真流式输出，体验滞重**
   - **位置**：`agent-server/app/main.py:648-650, 703-709, 781-788`、`src/features/assistant/chat/live-streaming-bubble.tsx:177, 455-473`、`src/features/assistant/chat/use-chat-stream.ts:220-233`
   - **现象**：
     - 只要 `history` 非空（即第 2 轮起）、或存在任何 `confirmed_memories`、或开启了 `chat_memory`（`can_write_memory`），`main.py:648` 就强制 `buffered = True`，一直憋到数据库落库后一次性吐出整段文本；且第 2 轮起每次先发 `mode="stream"` 再发 `mode="buffered"` 触发前端反复重置首字超时。
     - 服务端推送的 `{"type":"pending"}` 帧前端 `request-protocol.ts:230-263` 未处理，掉进断连重连分支；SSE 完成后前端又人为加了 780ms+120ms 的 UI 锁定与伪流式打字动画，且流式阶段闪现原始 Markdown 符号。
   - **建议**：在无工具调用的普通文本回合恢复真流式输出（隐私检查支持流式窗口切片 `split_stream_fragment` 已有现成实现），取消冗余双 `mode` 帧与人工结束锁。

6. **跨人关系建议引擎（`advice_engine.py`）架构错位：用 LLM 做 4 选 1 静态模板查表**
   - **位置**：`agent-server/app/agents/advice_engine.py:54-96, 172-187, 356-462`、`supabase/migrations/202612200165_advice_feedback_learning.sql`
   - **现象**：本地 100+ 行中文正则先把 A 的情绪笔记压缩为 `need`（3 枚举）+ `repeated`（布尔）+ `allowed_actions`（≤4 枚举）+ `brief`（布尔），然后花一次外部 LLM API 请求让模型从 4 个枚举里挑 1 个，最后渲染写死的 4 条静态本地模板（`_COPY` / `_CONCRETE_COPY`）。同时 `ACEPlaybookStore`（Python）与 `submit_advice_feedback`（SQL）维护两套演进逻辑。
   - **影响**：既多了一层无意义的 LLM 延迟/失败点/API 费用，又因为本地固定 4 句模板显得机械、与用户引导页承诺的“随反馈进化表达”不符。
   - **建议**：明确二选一——要么彻底去掉这一步外部 LLM 调用改为确定性本地策略引擎（0 延迟、0 费用、同样 100% 零泄露），要么在保持零原文出站的前提下用更丰富的受控情境标签让模型生成真正自然、不重复的轻巧建议。

7. **3 处已确认的后端真实代码 Bug**
   - **`agent-server/app/agents/chat_outgoing.py:107`**：判断 `"PRIVATE_SOURCE_ATTRIBUTION" in audit.violations`，但 `privacy_firewall.py:44, 91` 实际发出的错误码是 `"PRIVATE_ATTRIBUTION_LEAK"`，导致归因拦截返回了错误的提示文案（“包含无效字符或内部标识”）。
   - **`agent-server/app/agents/chat_sources.py:26-29`**：统计个人/共享记忆召回数量时漏掉 `"personal_chat"` 域，导致召回聊天长期记忆时 `personalCount` 静默少计。
   - **`agent-server/app/agents/recap_engine.py:394-395`**：`except ValidationError as exc:` 是死代码，因为 `openjiuwen.core.workflow` 会把组件内的 `ValidationError` 包装成 `ExecutionError` 抛出；叠加 `workers/background.py:560-563` 把所有复盘异常硬编码为 `MODEL_UNAVAILABLE`，导致管理台完全看不到真实失败原因。

---

### 1.2 P1：明显体验摩擦、权限边界疏漏与系统可靠性隐患

#### A. 前端体验与会话边界
- **协商对齐草稿交互割裂**（`src/features/negotiation/brief-editor.tsx:114, 211-215`, `pages.tsx:835-849`）：后端返回 `needsPublicRequest` 时点击“跳过，自己改”会让“我的确认稿”为空且提交按钮禁用；页面并列 4 个按钮（让 Mango 帮我整理 / 自己整理 / 保存草稿 / 提交想法）心智负担重；`openPeer()` 在条件未满时静默无反馈。
- **共同约定卡片截断时间/地点**（`src/features/cards/agreement-todo-card.tsx:423-426, 543-546`）：渲染时直接取 `splitInviteMeta(...).text`，把原本辛辛苦苦填的 `when` / `where` 标签静默丢弃。
- **私人助手交互细节**（`src/features/assistant/page.tsx:246-272`）：发送任何新追问都会静默把之前未点击的待办/卡片确认草案在 DB 标记 `dismissed`；术语在单轮内从“小约定”跳变成“共同约定”。
- **个人中心（`PersonalHub`）信息混杂与排序反直觉**（`src/features/memo/page.tsx`）：把双人空间的伴侣建议放进个人私密备忘标签页；`todoDayGroups` 按 `Math.abs(day - today)` 排序导致逾期多天的待办被埋到未来日期后面；`useDueTodos` 漏算已逾期未完成待办；编辑/删除藏在不支持键盘和无障碍的长按菜单 `LongPressCard` 里。
- **账号与资料摩擦**（`src/features/auth/public-auth.tsx:392, 426-450`, `profile-data.ts:22-27`）：密码重置用错 `"signup"` 错误语境，且 `verifyOtp` 在 `updateUser` 前就消耗掉一次性验证码，密码校验失败后用户被迫重新发验证码；历史 10–24 字长昵称用户连换头像都会被昵称长度校验挡住；“已绝版”头像页签对所有新用户暴露。
- **广场与漂流海缺少安全操作兜底**（`src/features/plaza/page.tsx:565, 839`）：删帖无二次确认；无法举报违规评论与违规漂流瓶回应；前端字数限制 280 字但报错文案写“1-500 字”。
- **复盘关闭即删旧信 & 日历不可点**（`src/features/memory/ai-settings.tsx:235`, `reviews/`）：关闭自动复盘直接永久清除历史复盘信件；`ReviewPostcard` 未展示周期范围 `period_start..period_end` 与 `source_count`；生活日历里的备忘和情绪条目不可点击查看详情。
- **空间与弹窗细节**（`src/features/spaces/hub.tsx:109-258, 333-356`）：原生 `<dialog>` 在请求 `busy` 时点击背景仍可关闭；Mango 陪伴空间右侧入口仍叫“一起决定”（无协商对象）；`SpaceSettings` 挂载冗余的 60 秒 `useSpaceSummary` 轮询。
- **7 处 `forOwner` / `sessionGuard` 边界缺口**：`src/lib/agent-client.ts:164, 201, 212`、`src/features/cards/agreement-page.tsx:43`、`src/features/cards/service.ts:306-322`、`src/features/spaces/summary.ts:32`、`src/features/negotiation/pages.tsx:138-149, 609-637`、`src/features/insights/feedback.tsx:168-172`（`submit_advice_feedback` 缺守卫）、`src/features/reviews/pages.tsx:107-127`（`localStorage("zhijian-first-letter-date")` 未按账号隔离）。另 `correct_memory` / `set_chat_memory_access` / `manage_shared_memory` 写完未触发 `syncMemoryVectors()`。

#### B. AI 引擎与业务契约
- **`draft_update_todo` 仅改截止日期也要求传全文**（`personal_assistant.py:589-596`）：如果长待办在 `ToolBudget.page()` 中被截断，模型把截断文本回传给 `content` 会直接覆写并损坏用户的完整待办正文。建议 `content` 改为可选参数（不传则保持原正文）。
- **陪伴空间 `is_solo` 永远为 `False`**（`personal_assistant.py:59, 934`）：自迁移 `0064` 引入 Mango 专属陪伴空间后，独处聊天携带真实的陪伴空间 UUID，导致 `relationship_id` 非空、`is_solo` 恒假，助手系统提示词仍用双人空间口径。
- **记忆写入与起草卡片互斥 & `forget_memory` 无条件覆盖回复**（`personal_assistant.py:571, 605, 650, 679, 909-915`）：用户一句话说“记住我不吃香菜，顺便帮我建个买菜待办”只能二选一；`forget_memory` 无条件用固定模板替换模型整段自然回答。
- **结构化输出零重试易白耗配额**：`recap_engine.py:68-72`（`title>24` / `summary>260`）、`mango_care.py:194-215`（超过 75 字直接消耗 24h 冷却）、`consolidation.py:92, 163-179`（3 条候选里只要 1 条 `quote` 有标点差异即整批报废）均无单次纠偏重试；`mango_care.py:94` 还把 `open_todo_count` 静默封顶在 8。

#### C. 后端架构、队列与后台任务
- **非 AI 纯 CRUD 经 `agent-server` 代理形成单点故障**：`POST /v1/wish-cards`（7 个动作全零 AI）和 `POST /v1/relationships` 的 `create/revoke-invite/leave` 只是转发 `rpc_as_user`，重启 `agent-server` 会连带中断非 AI 业务。
- **5 种互不兼容的 HTTP 错误信封**：自定义异常返回顶层 `{"code","message"}`、多数 `HTTPException` 返回 `{"detail":{"code","message"}}`、部分无 `code`、`personal_keys.py` 全部返回裸字符串 `{"detail":"..."}`（前端 `src/lib/api.ts:41-48` 读不到裸字符串，静默降级为泛化错误）；`auth.py:373-395` 把未识别 Postgres 错误一律映射为 `409 CONFLICT`（含过期 JWT 与非法输入）。
- **协商请求被聊天长队列饿死**：`foreground_ai.py:75-81` 中协商（2s 等待上限）与平台聊天（21s 等待上限）共用同一通道，排队满 16 条聊天时协商瞬间 503；`aligning` 并发锁（`main.py:835`）只按 `user_id` 锁定，阻塞同一用户在不同空间同时整理。
- **BYOK 错误码与密钥轮换隐患**：`personal_keys.py:23-24` 硬编码 `BASE`/`MODEL` 脱离 `Settings`；全局 8 并发校验上限（`429 KEY_CHECK_BUSY`）与全局 4096 票据上限（`503 KEY_CHECK_BUSY`）共用同一错误码；替换密钥先签发再删除非原子；SSE 内所有 BYOK 异常（含 80s 超时、DB 落库错、中途 `409 KEY_EXPIRED`）都被统一改写为 `PERSONAL_MODEL_UNAVAILABLE`。
- **后台 Worker 手动运行与定时调度并发分裂**：定时 `_lane()` 拿 DB `worker_lease` + `_model_slots(2)` 不拿 `_lock`；手动 `run_tasks()` 拿 `_lock` 却绕过 `worker_lease` 和 `_model_slots`，可与定时任务撞车；且 `/admin` 前端 `apiFetch` 硬设 15s 超时（`admin_ui.html:1817`），手动跑 60–300s 的批量任务几乎必超时。`run_advice_cycle(dry_run=True)` 返回全 0 假预览；`mango` 单 tick 限 5 人无 drain 循环，每小时窗口吞吐上限 60 人。
- **管理后台与 Embedding 接口暴露隐患**：`/admin`、`/v1/admin/*`、`/v1/internal/workers/run` 暴露在公网域名且无限流、被 `TrafficMetricsMiddleware` 排除形成监控盲区；`POST /v1/memory/sync` 无用户限流可打爆 Embedding 冷却；`admin.py` 自建独立 SQLAlchemy 连接池并每 60s 执行 ~12 条重查询（含 `list_users` 每行 8 个相关子查询 + 未转义 `ILIKE`）。

#### D. 数据库架构瓶颈与维护隐患
- **全局单一排他咨询锁 `private.lock_ai_state()`**（`0040:5`）：被 **83 个活跃函数** 和源表触发器调用。任一用户勾选待办、确认草案、协商投票或后台任一任务 tick 都会全局串行化所有无关用户的聊天和写入。
- **13 份迁移在运行期用 `pg_get_functiondef() + replace()` 改写线上函数源码**（如 `0120` 一次改 9 个、`0174` 一次改 9 个、`0176` 改 4 个）：没有任何一份静态 SQL 文件对应线上真实函数体，极易因空白符差异或补丁顺序错乱导致回放偏差。
- **极深的多层 `RENAME TO` 套娃调用链**：`execute_account_deletion` 达 **9 层**、热路径 `memory_source_authorization` 达 **6 层**、`negotiation_action`/`relationship_action`/`erase_private_data` 各 **5 层**、`wish_card_action`/`generation_action` 各 **4 层**。
- **OLTP 行触发器耦合外部 Python 向量表**：`private.joint_source_after()`（`0157:7-113`）在 `lightweight_agreements` UPDATE 事务内直接读取迁移目录里并未创建的 `private.openjiuwen_memory_vectors`，同步跑提取并拷贝向量，吞掉宽泛异常。
- **迁移卫生问题**：存在重复编号 `0126`（`202612140126` 与 `202612150126`）；`202612150126:129-205` 在 schema 迁移里直接按邮箱前缀 `136%` / `%@qq.com` 给创始账号发放头像。

---

## 二、全项目 API 功能清点与分功能评测集方案

### 2.1 结论：每个使用 LLM / Embedding API 的功能都应有小而精的固定评测集

之前的 `product_eval_v2.json`（325 题）虽已剔除 27 道极端算术/杂物题，但历史重心高度偏斜在私人助手聊天与多轮记忆上；其余 7 个同样调用外部 LLM/Embedding API 的核心功能（协商对齐、中立调解、纵向复盘、Mango 主动关怀、跨人关系建议、跨源记忆提炼、双域向量召回）缺少独立、标准化的固定评测集。

遵循“**先用模拟模型把程序边界、隐私防线、数据库契约和错误兜底测透，等架构稳定后再统一做少量真实模型抽检**”的原则，我们清点了全项目全部外部 API 入口：

| # | 功能模块 | 外部 API 类型 | 正式入口 / 引擎文件 | 固定评测集 | 用例数 | 离线模拟测试结果 |
|---|---|---|---|---|---:|---|
| 1 | 私人助手 Mango（对话/工具/待办卡片/聊天记忆） | LLM（流式+工具）+ Embedding | `POST /v1/personal-agent{,/own}`<br>`app/agents/personal_assistant.py` | `agent-server/evals/features/personal_assistant.json` | 12 (`PA01`–`PA12`) | **12/12 通过** |
| 2 | 协商表达整理（对齐草稿） | LLM（JSON） | `POST /v1/negotiation (align)`<br>`app/agents/brief_alignment.py` | `agent-server/evals/features/brief_alignment.json` | 8 (`BA01`–`BA08`) | **8/8 通过** |
| 3 | 中立第三方协商调解（生成平衡提案） | LLM（JSON）+ Embedding | `POST /v1/negotiation (generate)`<br>`app/agents/neutral_mediator.py` | `agent-server/evals/features/neutral_mediator.json` | 9 (`NM01`–`NM09`) | **9/9 通过** |
| 4 | 跨维度纵向复盘来信 | LLM（JSON） | Worker `recap`<br>`app/agents/recap_engine.py` | `agent-server/evals/features/recap_engine.json` | 8 (`RC01`–`RC08`) | **8/8 通过** |
| 5 | Mango 陪伴空间主动轻关怀 | LLM（JSON） | Worker `mango_care`<br>`app/agents/mango_care.py` | `agent-server/evals/features/mango_care.json` | 8 (`MC01`–`MC08`) | **8/8 通过** |
| 6 | 跨人关系小建议（闭合枚举 + ACE） | LLM（JSON） | Worker `advice`<br>`app/agents/advice_engine.py` | `agent-server/evals/features/advice_engine.json` | 8 (`AD01`–`AD08`) | **8/8 通过** |
| 7 | 跨源个人长期记忆提炼与新旧对比 | LLM（JSON） | Worker `memory/cross_source`<br>`app/memory/consolidation.py` | `agent-server/evals/features/memory_consolidation.json` | 8 (`CO01`–`CO08`) | **8/8 通过** |
| 8 | 双域向量同步、召回与协商旧事实扩展 | Embedding | `app/memory/dual_domain.py`<br>`app/memory/negotiation.py` | `agent-server/evals/features/memory_recall.json` | 8 (`MR01`–`MR08`) | **8/8 通过** |
| — | *非 LLM 澄清* | *纯 SQL / 仅外部探活* | `process_shared_extraction`（纯 SQL 仅写向量队列）、`/v1/advice/feedback`（零 LLM）、BYOK `/v1/models` 校验、管理台 `/user/balance` | 已纳入索引说明与路由回归清单 | — | — |

- **索引文件**：[manifest.json](../../agent-server/evals/features/manifest.json)（总计 **69 个高信噪比真实业务用例**）。
- **自动化模拟测试套件**：[test_feature_eval_suites.py](../../agent-server/tests/test_feature_eval_suites.py)（含 1 项索引与结构完整性校验 + 69 项真实引擎模拟执行 + **4 项严格 `xfail` 实证探针**，专门锁定下方第 3 节暴露的 4 个过防 Bug，修复后会自动变红提醒解锁）。

### 2.2 与评测强绑定的核心数据库硬契约（供后续重构对照）

| 模块 | 必须满足的数据库硬不变量（摘自迁移 0001–0178） |
|---|---|
| 聊天与工具 | `p_message` 1–2000 字、`p_answer` 1–8000 字；单轮 `tool_sources` 上限 240 行；`chat_search_sources` 严格校白名单键与日期格式；`memoryAction.quote` 必须是本轮 `p_message` 精确子串（1–300 字），`update` 的 `subject` 必须是旧记忆原文子串（2–20 字）。 |
| 待办与卡片确认 | `resolve_agent_draft` 校验 `requires_confirmation: true` 且对话历史有效；`todo_update` 必须精确命中本轮读到的**唯一一条**未完成待办（内容 + 截止日 + 秒级创建时间 + revision 全一致）。 |
| 协商生成与提案 | `privacy_risk_flag` 必须为 `false`；`proposals.title` 1–100、`description` ≤2000、`rationale_public` ≤1000、`tasks_json` ≤5；生成完成前重验 `approved_brief`（及可选 `original_brief`）SHA-256；`extend_negotiation_recall` 仅在已有 3 条共享事实时最多再补 3 条并校 SHA-256。 |
| 记忆提炼 | 单批 1–15 条来源、≤25 条旧记忆、≤5 条候选（8–240 字）；`evidence.quote` 2–80 字且为活源精确子串；`related_memory` 必须匹配本批快照版本。 |
| 复盘 / 建议 / 关怀 | 复盘门槛 ≥4 条且 ≥60 字，`title` 1–40、`summary` 1–1800、`advice` 1–180；跨人建议 `title` 1–40、`body` 1–500 且动作 ∈ 4 枚举 + `none`；Mango 关怀发前在锁内重跑 `mango_care_batch()` 校验无新记录/免打扰。 |

---

## 三、剩余不标准防御性工程清单

### 3.1 必须保留的程序硬边界（勿删）
- **账号与空间隔离**：PostgreSQL RLS、`private.*` 权限回收、`SECURITY DEFINER + search_path = ''`、`x-expected-user-id` 身份围栏、跨人私聊/日记阻断。
- **密钥与凭据安全**：BYOK 内存分片 AES-GCM 票据、URL 锁定、禁代理/禁重定向、`personal_keys.py` 错误脱敏、聊天记忆凭据（密码/API Key/银行卡）拒写。
- **确认与幂等安全**：所有待办/心意卡/小邀请走确认卡片、`requestId` 幂等租约、版本乐观锁、`extend_*_recall` 账本 + SHA-256 复核、向量全批成功后才 `ack_vector_changes`。
- **出站隐私防线**：UUID/系统内部字段清洗、协商 `private_original` 保密背景与逐人归因拦截、Mango 关怀待办标题不入模。

### 3.2 应清理或简化的不标准/过度防御工程

#### A. AI 引擎层（含 4 个已用模拟测试现场复现的过防 Bug）
1. **`agent-server/app/agents/negotiation_privacy.py:20-24, 46-70, 127`（已复现 `xfail`）**：前置正则用极窄的 `_DISCUSS` / `_PLAN` / `_DETAILS` 强行切分公开诉求，甚至第 127 行写死“凡包含逗号 `，` 的句子全部清掉”——导致完全正常的中文协商表达（如“这周日我不想去吃火锅聚餐，想在家简单吃点清淡的。不要告诉对方是因为我刚体检查出胃炎。”）以 0 次 LLM 调用直接被短路成 `needsPublicRequest=True`。应把公开/保密语义剥离交回模型 + 后置保密短语核验，而非前置正则乱杀。
2. **`agent-server/app/agents/chat_outgoing.py:42-43`（已复现 `xfail`）**：同一句用逗号分隔时，把保密从句前的公共邀请从句也拖进 `self.secrets`（如“帮我起草小邀请，约周六下午散步，不要告诉对方我绩效被批评了”把“约周六下午散步”也拉黑），导致合法的干净小邀请卡片反复被拒。
3. **`agent-server/app/agents/chat_reads.py:26-67`（已复现 `xfail`）**：`_PEER` 正则仅豁免了 `室友(?!有关|相关)`，导致用户查自己记录的正常提问（如“帮我查一下和伴侣有关的备忘”、“回忆和老公出去玩的记忆”）被误判为“窃看他人隐私”并清空所有读工具与对话历史。
4. **`agent-server/app/agents/chat_memory.py:105-108`（已复现 `xfail`）**：`_REFUSE`（“别记住”）直接清空全部写工具集合，连带把 `forget_memory` 也禁用了——用户说“别记住我刚才的吐槽，顺便把之前那条记忆忘掉”无法执行遗忘。
5. **`agent-server/app/agents/mango_care.py:64-90`**：`_QUIET_REQUEST` 正则把吐槽他人（“不想再收到老板的消息”）误判成暂停 Mango 关怀，且必须整句精确匹配 `_RESUME_REQUEST` 才能恢复；应在数据库中增加明确的免打扰状态开关而非靠扫描 72 小时情绪正文猜正则。
6. **`agent-server/app/agents/neutral_mediator.py:152-154, 288-293`**：对双方明确授权公开的 `approved_brief` 也执行 8-gram 禁复述审计，与提示词要求“准确保留具体地点、时间、金额条件”直接冲突；应区分 `private_original`（严格 6-gram + 归因禁泄）与 `approved_brief`（允许自然保留硬条件事实）。
7. **`agent-server/app/agents/brief_alignment.py:41-51` & `main.py:916, 928`**：`may_use_context()` 中文正则在单次协商生成中被重复执行 3 次。
8. **`agent-server/app/agents/chat_filters.py:6-13`**：`wants_next_page()` 用严格 `re.fullmatch` 匹配翻页口语且在 `main.py` 跑两次，稍有口语变化即翻页失效。

#### B. 数据库 SQL 内嵌 NLP 正则（9 处非标准 SQL 文本启发式）
- `begin_chat_request`（`0175:52`）：SQL 内硬编码中英文正则决定是否展开全历史 `expanded_history`。
- `private.mango_care_batch`（`0159:43-63`）：SQL 内 260+ 字中文正则从情绪正文猜免打扰/恢复/困扰状态（无真实状态列，72 小时后自动失效）。
- `private.negotiation_action`（`0170:164-166`）：SQL 内中文正则静默覆盖显式 `referenceContext=true` 并双向关闭双方共享上下文。
- `list_cross_source_candidates`（`0156:119-160`）：在 SQL CTE 里手写整套中文 NLP（25 词变化触发正则、36 停用词替换、6 动词抽取、双字 Han bigram 切分 + 无索引 `LIKE ANY` 扫描）。
- `snapshot_chat_history`（`0141:86`）& `chat_history_excerpt`（`0171:10-16`）：SQL 内硬编码中文关键词正则打分与截断。
- `insert_cross_source_memory_candidates`（`0153:140`）：12 词临床/敏感子串黑名单，否定句/正常语境也会整批回滚。
- `private.mango_warm_reply`（`0064:123-165`）、`private.communication_signal`（`0050:11-17`）、`submit_advice_feedback`（`0165:59-66`）：把前端问卷中文原句与 LLM 提示词硬编码在 PL/pgSQL 中。

#### C. 后端服务与前端层
- **Python 与 SQL 双重重复校验/SQL 手抄**：`admin.py:177-392` 手抄 182 行 SQL 克隆 `next_advice_candidate`；`main.py:137-257` 重复校 Postgres 已校验的 `RelationshipRequest` / `WishCardRequest` 与邀请码规范化；`workers/background.py:45-61, 608-611` 重复算复盘门槛和 `prefer_brief`；`main.py:561` & `204` 要求前端写死 `consent: true` / `confirm: true`。
- **过度复杂的排队与厂商耦合补丁**：`foreground_ai.py` 为把队列从 16 扩到 24 引入复杂滑动窗口 burst-wave 状态机；`workers/background.py:153, 929-936` 把 250ms 合并等待硬绑在 `embedding_batch_size == 10`（DashScope 特化）；`personal_keys.py:41` 冗余硬校验 `sk-` 长度正则；`auth.py:376-395` 用子串匹配 Postgres 错误文本而非结构化 SQLSTATE/错误码；`admin_ui.html:1772-1776` 用正则反解析展示态 `"CST"` 字符串。
- **前端脆弱解析与硬编码补丁**：`use-chat-stream.ts:21-29` 用中文正则匹配 SSE 提示文案；`assistant/page.tsx:507-510` 用中文错误子串判状态；`cards/postcard.tsx:33-50` 把结构化邀请时间/地点拼成纯文本 `时间：/地点：` 再用正则拆回；`insight-panel.tsx:12-19` 在前端替换模型转义的 `\n`；`agreement-page.tsx` 等处 5 次拷贝 `requestAnimationFrame` 弹簧动画循环并在每帧 `setState`；`negotiation/agenda.ts` 叠加轮询+Realtime+visibilitychange 并探测 TanStack 内部 `query.promise`；`negotiation/pages.tsx:471-475` 用客户端本地时钟 `Date.now()` 判租约过期。

---

## 四、全仓库旧兼容设计与死代码清点（开发阶段可安全清理）

由于当前仍处于开发阶段且明确**不做旧客户端兼容**，以下全部历史兼容层均可分批彻底移除，显著降低系统复杂度与回归风险。

### 4.1 数据库与迁移脚本层（`supabase/migrations/`, `scripts/`, `infra/supabase-selfhost/`）

| 类别 | 具体对象与位置 | 现状与清理建议 |
|---|---|---|
| **3 个旧函数重载** | `public.begin_chat_request(4参)` (`0170:135`)、`public.start_negotiation_generation(5参)` (`0170:305`)、`private.snapshot_chat_history(3参)` (`0141:105`) | 均为转发到新版签名的薄封装，无新版调用方；直接 `DROP FUNCTION` |
| **13 个废弃/冗余 `public` RPC** | `set_negotiation_share_brief` (`0167:149`)、`get_peer_shared_brief` (`0167:156`)、`space_cards` (`0122:56`)、`space_card_list` (`0126:47`)、`get_personal_memory` (`0083:84`)、`charge_ai` (`0001:236`)、`erase_private_data` (`0005:18`)、`save_chat_with_context` (`0098:107`)、`publish_relationship_advice` (`0165:166`)、`claim/extraction/finish/fail_extraction_job` (`0146`/`0060`)；另有 `get_space_summary`（改由 `space_home` 替代）和 `chat_read_sources`（统一用 `chat_search_sources`） | 0 正式调用方或仅余单处旧引用；同步改掉最后调用方后集中 `DROP` |
| **5 个已 REVOKE 未 DROP 的僵尸 RPC** | `save_agent_message_metadata`、`update_agent_message_draft_state`、`set_memory_consent`、`set_advice_setting`、`set_advice_settings` | 已剥夺全部角色权限但仍留在 `pg_proc` 污染清单；直接 `DROP` |
| **9 个孤儿 `private` 死函数** | `advice_job_context_before_p4`、`advice_template_baseline`、`chat_request_context_p2`、`get_personal_memory_before_learning`、`get_personal_memory_p2`、`list_memory_consents_before_p4`、`memory_unit_valid_pre_p3`、`publish_relationship_advice_before_p4`、`publish_relationship_advice_p0a` | 扁平化后遗留死代码，0 活跃调用方；直接 `DROP` |
| **36 个套娃重命名包装函数 + 13 份自改源码迁移** | `execute_account_deletion` (9层)、`memory_source_authorization` (6层)、`negotiation_action`/`relationship_action`/`erase_private_data` (各5层) 等 | 新增一份干净的“平铺收口迁移”，把最终版本写成完整、可读的单函数并 `DROP` 全部 `_pre_p0/_p2/_before_*` 中间层 |
| **兼容视图、锁死列与历史痕迹** | `private.memory_comparison_dependencies` 视图 (`0119:44`)、`private.legacy_context_blocks` (`0041:73`) & `context_artifacts.legacy_scene` (`0042:3`)、`personal_items.ai_opt_in` 锁死列 (`0007:9`)、`relationship_advice.policy_version` & `private.advice_policies` (`0052`)、`profiles.display_name <= 24` 宽松约束 | 在确认库内无历史脏行后统一收缩掉旧列、旧视图与每次对话/编辑必查的 `legacy_context_blocks` 开销 |
| **陈旧脚本与运维残留** | `scripts/chat-preview.mjs`、`journal-preview.mjs`、`ring-debug.mjs`（硬编码旧云端 Supabase key `sb-qhrhbklpuwbzllmbqpsk-auth-token` 与旧 `pages.dev`）；`test-p0-postgres.mjs`、`test-p3-postgres.mjs --legacy-daily`；`table-inventory.mjs:38` 扫描已删除的 `supabase/functions`；`sync-demo-styles.mjs` 同步 `demo1`；`preflight-profile-names.sql`；`restore-drill.sh:86-90` 旧列名检查 | 清理过期预览脚本与废弃测试分支，保持脚手架与现网架构一致 |

### 4.2 后端与 AI 引擎层（`agent-server/app/`）

1. **死 SDK 对象与 ~200 行无用样板**：`DualDomainMemoryService` 初始化了从未被调用过的 `openjiuwen.LongTermMemory (self._ltm)`（`dual_domain.py:181-226`），甚至因此把 `pgvector` 启动错误绑死到 `llm_configured`；`pgvector_adapter.py` 中 ~200 行抽象基类方法仅服务于它。
2. **废弃/冗余 HTTP 路由**：
   - `POST /v1/advice/feedback`（`main.py:1101-1175`，注释明确写明“Legacy clients”，0 前端调用方，白占 75 行租约代码）
   - `POST /v1/memory/recall`（`main.py:1069-1090`，0 前端调用方，且 `confirmedMemories` 字段完全被忽略）
   - `GET /v1/advice/playbook/{relationship_id}`（`main.py:1177-1194`，前端优先直调 RPC，异常回退时后端又调同一个 RPC）
   - `POST /v1/internal/workers/run`（与 `/v1/admin/workers/run` 重复，且 `config.py:96-98` 仍允许回退使用 `SUPABASE_SERVICE_ROLE_KEY`）
3. **死代码与未消费字段**：
   - `create_recap_dreaming_orchestrator()`（`recap_engine.py:416-428`，从未调用却仍在 `/health` 宣称）
   - `MediationConditionsError` & 6-key brief 兜底（`neutral_mediator.py:87, 332`、`main.py:972-976`）
   - `main.py:678, 719-720` 的 `run_turn()` 回退（不支持 BYOK）；`auth.py:270-295` 的 `select_as_user` & `AuthUser.email`
   - `TurnAccess.required/item_kind/memory_scope` & `plan_reads()`；`chat_context.py:51-67, 199-233`；`negotiation_privacy.py:35, 170-182`（`_FACT`, `reveals_withheld`）；`brief_alignment.py:30-34`（`_QUESTIONS`）；`mango_care.py:126` 被丢弃的 `recent_chat` 参数；`workers/background.py:685` 永为 0 的 `would_send`；`config.py:18-19` 未用的 `agent_server_host/port`
   - `main.py:733-737` 写死 `"recalledMemories": []` 与前端不读的 `privacyAudit`/`contextStats`/`_agentMeta`；`main.py:153` 为旧端保留可选的 `RelationshipCreateReq.requestId`
   - `admin.py` 每 60s 查询计算但 `admin_ui.html` **从未渲染的 25+ 个概览字段**（含专用 `plaza_reports` DDL 探测查询、legacy 3-bucket `modelUsage`、旧 `trend7d` 键名、旧 `combinedReview` 标签、`zhijian-pg-*.sql.gz` 备份匹配、`to_regclass` 预检）。
   - `main.py:1056, 1124, 1191` & `advice_engine.py` 无 Supabase 时的本地 JSON 文件演示兜底，以及 `config.py:54` 与运行时命名不匹配的 `memory_vector_backend="memory"`。

### 4.3 前端层（`src/`）

- **空目录与死文件/死导出**：空目录 `src/features/demo/`；未引用文件 `src/features/memory/suppressed-sources.tsx`（建议复活挂载而非直接删）、`letter-stamp.tsx`、`stream-pacer.ts`、`streaming-indicator.tsx`；死导出 `NegotiationProgress`、`cardTemplates`、`PageIntro`/`DecisionHero`/`Unavailable`、`RelationshipScene`、`BrandMark`、`ArtIcon`、`DateFilterButton`、`Topic`/`Data`、`useCompletedTodoCount`、`THREE_DAYS_MS`、`beijingTime`、`beijingMonthRangeUtc`、`formatRelativeTime`。
- **旧路由与旧兼容逻辑**：旧路由 `/spaces/:id/notes` 与 `/spaces/:id/tasks`；`agent-client.ts:49-74` 旧响应白名单；`insight-panel.tsx:42-45` 旧 `count===0` 兼容；`request-protocol.ts:311-317` 旧 sessionStorage 清洗；`negotiation/pages.tsx:827-833` 旧贡献历史回填与 `isAgentServerEnabled()` 残余；`cards/service.ts:30-31, 274, 312-317` pre-099 回复匹配与废弃缓存键 `["light-agreements"]`；`shared-service.ts:47-53` 滚动发布 `m.type === "pattern"` 过滤；`cadence_days: 5|7|14` 旧周期兼容；`personal_items.ai_opt_in: z.literal(false)`；`notices-data.ts:47-82` 硬编码个人邮箱的静态公告兜底；`assets.tsx:11-19` 6 个插画 key 指向同一张 webp；原型期残留命名 `dogcat-v15/`、`glass-dock-v18`、`join-v18`。

---

## 五、分批落地整改建议（供确认优先级）

建议按“**先修影响用户最大、投入最小的高危体验与 Bug，再集中拆除旧兼容与过防债务**”的顺序分 5 批推进，每批均可独立验证上线：

1. **Batch 1 — 高危体验与实证 Bug 修复（投入小、体感提升最大）**
   - 前端：协商第 4 步展示完整提案内容；心意卡失败保留草稿与弹窗不丢数据；记忆冲突替换展示旧记忆原文；挂载 `suppressed-sources.tsx` 让“不再记忆”可恢复；修补 7 处 `forOwner`/`sessionGuard` 缺口与密码重置 OTP 流程；修复 `PersonalHub` 逾期排序与 `AgreementTodoCard` 丢失时间/地点。
   - 后端：修 3 个代码 Bug（`chat_outgoing.py:107` 错误码、`chat_sources.py:26` 计数、`recap_engine.py:394` 异常捕获）；修 4 个 `xfail` 实证过防 Bug（`chat_reads.py`、`chat_outgoing.py`、`negotiation_privacy.py`、`chat_memory.py`）；放开 `draft_update_todo` 的 `content` 为可选；区分陪伴空间与双人空间提示词。
2. **Batch 2 — 流式聊天、结构化重试与建议引擎瘦身**
   - 恢复普通对话回合真流式输出、消除双 `mode` 帧与前端人工锁；给 `recap` / `mango_care` / `consolidation` 增加轻量单次格式重试并准确上报失败码；对 `advice_engine` 做架构拍板（去冗余 LLM 查表或升级表达），同时统一 HTTP 错误信封与后台 Worker 手动/定时共用锁机制。
3. **Batch 3 — 后端与前端旧兼容大扫除**
   - 删除 `self._ltm` 死代码与 `pgvector_adapter` 冗余实现、删除 `/v1/advice/feedback` / `/v1/memory/recall` / `/v1/advice/playbook` / `/v1/internal/workers/run`、清理 25+ 未渲染管理台查询与 15+ 死前端文件/旧路由/陈旧预览脚本。
4. **Batch 4 — 数据库收口与锁优化（需单独做备份+恢复演练）**
   - 单次收口迁移：Drop 3 个旧重载 + 18 个废弃/僵尸 `public` RPC + 9 个孤儿 `private` 函数；把 9 层/6 层/5 层套娃函数和 13 份运行期自改源码函数平铺为干净可读的单一定义；移除 `legacy_context_blocks` 与 `personal_items.ai_opt_in`；评估将全局 `private.lock_ai_state()` 细粒度拆分（按用户/空间加锁）并把 SQL 内嵌中文 NLP 正则迁回应用层或显式状态列。
5. **Batch 5 — 真实模型抽检验收**
   - 待 Batch 1–3 架构稳定后，用本次沉淀的 `agent-server/evals/features/`（69 个核心用例）跑一次低成本真实 DeepSeek 模型抽检，对比模拟验收基线封板。

---

## 六、已落地执行记录（2026-12-24）

- **阶段一（后端与 AI 引擎）**：修复 3 处代码 Bug（`PRIVATE_ATTRIBUTION_LEAK` 常量、`chat_sources` 统计口径、`recap_engine` `ExecutionError` 解包）、修复 4 项实证过防缺陷（`chat_reads` 含伙伴名自述、`chat_outgoing` 逗号句拖累、`negotiation_privacy` 公共请求与自包含保密理由、`chat_memory` 单轮拒存不影响遗忘）、放开 `draft_update_todo` 的 `content` 可选、恢复普通对话真流式与 BYOK/超时错误码、增加 `recap`/`mango_care`/`consolidation` 单次格式重试、清理 `self._ltm` / `create_recap_dreaming_orchestrator` / 3 个零调用旧 HTTP 路由。
- **阶段二（前端体验、流式动画与会话边界）**：修复协商第 4 步完整展示与“跳过自己改”、心意卡失败保草稿与弹窗、`AgreementTodoCard` 保留时间地点、记忆替换展示旧记忆原文并支持共同模式记忆停用与即时同步向量、挂载 `SuppressedSources`、补齐 7 处 `forOwner`/`sessionGuard` 缺口、优化流式气泡行内粗体过滤与动态收尾节奏、修正个人空间逾期排序与密码重置校验、删除死文件 `streaming-indicator.tsx` 与旧兼容逻辑。
- **阶段三（数据库与脚本）**：新增迁移 [202612240179_streaming_and_shared_memory_archive.sql](../../supabase/migrations/202612240179_streaming_and_shared_memory_archive.sql)（`begin_chat_request` 恢复普通轮次真流式、`manage_shared_memory` 支持停用 `pattern` 共同记忆且仍禁止 `forget`/`shared_fact`、清理 9 个孤儿 `private.*` 历史包装函数），移除 3 个过时预览脚本。
- **阶段四（数据库深层套娃平铺收口）**：新增迁移 [202612240180_flatten_wrapper_functions.sql](../../supabase/migrations/202612240180_flatten_wrapper_functions.sql)，将全库 17 组历史套娃函数链（含 9 层 `execute_account_deletion`、6 层 `memory_source_authorization`、4 层 `erase_private_data`/`negotiation_action`/`relationship_action` 等）全部平铺为清晰单一实现，并彻底删除 37 个历史中间层包装函数，全库残余历史包装函数归零。
