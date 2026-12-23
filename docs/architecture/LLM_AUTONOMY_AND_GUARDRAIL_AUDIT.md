# 知间 · 大模型自主决策与过度防御治理审计及分阶段重构方案

> **审计基准**：Git 提交 `86ec151`（2026-12-24）｜**覆盖范围**：`agent-server/app/` 全量智能体、记忆、检索、护栏模块，`supabase/migrations/175–177` 关键 SQL 契约，以及 `agent-server/tests/` 全量模拟测试套件。
> **前序文档**：历史接口成本与向量审计见 [API 与向量记忆深度审计](API_AND_VECTOR_MEMORY_AUDIT.md)；现行系统架构见 [系统架构](README.md)。

---

## 一、核心原则：重新划分「程序职责」与「模型职责」

知间已经具备扎实的底层数据库隔离、租约、撤权和版本校验能力。但随着历史评测题不断补丁化，Python 业务层堆积了大量正则意图猜测、工具参数覆盖、隐藏二次改写、文本砍句与静默模板兜底。这些过度防御不仅与大模型分工错位，还会直接伤害真实用户体验（例如翻倍延迟、破坏流式输出、砍碎温暖来信、误拦用户自己的草稿或有效工具调用）。

本次分阶段治理遵循两项铁律：

1. **清晰的职责边界**：程序只守硬边界，把语言理解、检索规划、情绪体会、记忆取舍与自然表达交还给模型。
2. **以功能好用、体验自然、设计合理为准**：不为「去正则」而机械删除合理保护。例如跨用户关系建议（把 A 的私密情绪转化为发给 B 且不经 A 逐字审阅的建议）采用闭集动作 + 本地安全文案来保证零泄漏，这是合理的隐私架构，应予保留；而复盘来信、私人助手、私人整理、调解与 Mango 主动关怀中明显破坏自然体验的规则警察与静默固定文案替换，则应果断清理。

| 应由程序保证（硬边界，绝不放松） | 应交给模型决定（语义与表达，减少硬干预） |
| --- | --- |
| 账号与空间隔离（JWT、RLS、成员校验、单人/双人边界、他人私聊/私人记录隔离） | 是否需要查询记录、是否尊重本轮用户临时口头范围偏好 |
| 账户级授权与写入防线（`memory_consents` / `chat_memory_version`、明确拒存、凭据拦截、免打扰/静默开关） | 查询哪些记录、使用什么筛选条件与关键词 |
| 私密信息不得泄露（跨用户防 8-gram 原文复述、保密原因隔离、UUID/内部字段与凭据过滤） | 如何理解用户的情绪、隐含需求与上下文语境 |
| 写入事务、幂等与并发安全（`requestId` 租约、`finish_chat_request` / `resolve_agent_draft` 原子提交） | 哪些信息值得长期记忆、何时更新或合并 |
| 待办、心意卡、小邀请统一确认卡片（`requires_confirmation: true` + 前端显式确认 + `resolve_agent_draft` / `WishCardSendReq.confirm: True`） | 如何组织自然、温暖、贴合语气的回复表达 |
| 操作是否真正成功（以数据库实际提交结果为准，写入失败绝不回传成功文案或静默假成功） | 如何综合已有事实与时间线 |
| 记忆来源及版本有效性（乐观锁版本校验、来源撤权/删除即时失效、原文归属校验） | 如何判断信息是否发生变化、冲突或恢复 |

---

## 二、工具与结构化输出的 JSON Schema 合规审计

参照标准工具定义格式（完整声明 `type`、`enum`、`description`、`additionalProperties: false` 与合理约束），核查结果如下：

| 模块 | 文件 | 现状与主要缺口 | 整改方向 |
| --- | --- | --- | --- |
| 私人助手工具（10 个，按单人/双人与记忆开关暴露） | [chat_tool_schema.py](../../agent-server/app/agents/chat_tool_schema.py) · [chat_todo_drafts.py](../../agent-server/app/agents/chat_todo_drafts.py) · [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) | 原有缺口全部治理完毕：① 补齐 `read_my_emotions.mood` 15 个标准情绪标签 + `distress` 枚举；② 彻底移除直写库的 `manage_todo` 与 `finish_chat_todo`，将待办拆分为独立的 `draft_new_todo(content, due_date)` 与 `draft_update_todo(ref, content, due_date, clear_due_date)` 确认卡工具（单人/双人均可用），`draft_action_suggestion` 仅在双人模式专职心意卡/小邀请（`enum: ["wish_card", "invitation"]`）；③ 补齐日期 `YYYY-MM-DD` 正则 `pattern`；④ `read_my_memos` 与 `recall_my_memories` 改用结构化数组 `keywords` / `aliases` 并消除 `topic` 静默吞参；⑤ 清理工具返回值中的行为说教 | 已完成治理并保持单人/双人工具列表 100% 稳定（提升 DeepSeek KV 缓存命中） |
| 6 个非聊天结构化引擎 | [brief_alignment.py](../../agent-server/app/agents/brief_alignment.py) · [neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) · [recap_engine.py](../../agent-server/app/agents/recap_engine.py) · [mango_care.py](../../agent-server/app/agents/mango_care.py) · [advice_engine.py](../../agent-server/app/agents/advice_engine.py) · [consolidation.py](../../agent-server/app/memory/consolidation.py) | 均采用 `response_format={"type": "json_object"}` + 提示词示例 + Pydantic 事后校验（适配 DeepSeek 兼容路径），但提示词里混杂了大量评测补丁与重复禁令，字段语义未集中沉淀 | 保持 DeepSeek 兼容的 `json_object` + 严格 Pydantic 校验，同步精简提示词与字段说明，去除事后词表警察 |
| 正式前端与客户端层 | [src/lib/api.ts](../../src/lib/api.ts) · [src/lib/agent-client.ts](../../src/lib/agent-client.ts) | 无前端正则拦截模型回复或覆盖参数，保持不动 | 无需改动 |
| 本地硬件桥接（未入库） | `xiaozhi-mcp/zhijian_tools.py`（本地未追踪目录） | 7 个 MCP 工具缺 `additionalProperties: false` 与数值上下界，`zhijian_log_emotion.mood` 缺 `enum` 且示例词与正式 15 标签不一致 | 不纳入主仓库提交，后续硬件联调时单独对齐 |

---

## 三、六个专项审计发现与逐功能优化方案

### 第一阶段：工具权限与自主决策

**现状问题**：
- **正则覆盖模型参数**：[chat_search.py](../../agent-server/app/agents/chat_search.py) L168–202 调用 [chat_filters.py](../../agent-server/app/agents/chat_filters.py) 的 `infer_filters()`，一旦命中中文正则就直接清空模型自己传入的 `filters = {}` 并覆盖；`comparison_periods()`（L171–183）会在多时段对比时直接拒绝模型合法日期范围；[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L285–296 也在调用模型前用 `infer_filters()` 预拦截。
- **正向意图正则藏工具**：[chat_reads.py](../../agent-server/app/agents/chat_reads.py) L196–229 的 `_todo_operation()` 只有在命中狭窄动词模板时才暴露 `manage_todo`，用户说“记得提醒我周五缴水电费”或“把明天的事往后推一天”容易被直接藏掉工具；[chat_outgoing.py](../../agent-server/app/agents/chat_outgoing.py) L63–74 的 `requests_card()` 在 [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L665–666 用正则否决 `draft_action_suggestion`。
- **口语误判为硬排除**：[chat_reads.py](../../agent-server/app/agents/chat_reads.py) L46, L321–324 的 `_SOURCE_ONLY_END` 会把“翻下随记就好”这类随口说法当作硬排除，直接封掉历史对话、沟通偏好和其他工具。
- **记忆工具互斥锁**：[chat_memory.py](../../agent-server/app/agents/chat_memory.py) L169–185 通过 `翻译|转述|改写|复述` 与 `_FORGET` 正则把整轮锁死在单一工具集，一旦误命中（如用户随口说“差点忘了带伞”），不仅禁止 `remember`/`update_memory`，还会触发回复覆盖。

**优化方案（兼顾体验与安全）**：
- **保留硬权限边界**：`plan_access()` 仅保留跨人隐私拦截（询问另一成员私聊或私人记录时阻断读取工具，防止把提问者自己的记录当成对方记录）；移除单轮口语拒查/缩范围正则（如“别碰”“这次别查备忘”“别参考长期记忆”“只按本条消息回答”），把单轮是否查记录交还模型自主理解，真正的持续关闭来源由数据库 `memory_consents` / `chat_memory_version` 与 RLS 强制保障。同时保留单人/双人空间隔离、`wants_next_page()` 续页租约校验，以及 `chat_memory.py` 中的 `_REFUSE` 明确拒存与 `_SECRET` 凭据拦断。
- **放开模型自主决策并统一确认卡片**：
  - `record_query()` 信任模型传入的结构化参数，仅做**纯格式/范围/枚举与授权种类校验**（合法 `YYYY-MM-DD`、`start_date <= end_date`、合法 `mode`/`status`/`date_field`/`mood`/`page`/`limit`、`item_kind` 授权收窄），不再用 `infer_filters()` 清空覆盖模型参数，不再用 `comparison_periods()` 拦合法分段查询。
  - **待办拆分为独立新建/修改确认卡片工具**：彻底移除未经确认直写数据库的 `manage_todo`、`chat_todo.py` 与 SQL `finish_chat_todo`（见 [迁移 178](../../supabase/migrations/202612240178_todo_draft_cards.sql)）。单人与双人模式均开放 `draft_new_todo(content, due_date)` 与 `draft_update_todo(ref, content, due_date, clear_due_date)`，分别生成 `kind: "todo"`（写 `due_at`）与 `kind: "todo_update"`（前后对比展示 + `revision` 乐观锁原位更新）确认卡片；`draft_action_suggestion` 仅在双人模式开放且专职 `wish_card` / `invitation`。所有草案统一强制 `requires_confirmation: True`，由前端点击确认后经 `resolve_agent_draft` 落库。私密待办草案仅做 UUID/内部字段/控制字符卫生校验；对外卡片仍保留保密条款与私密情绪日记防泄漏校验。
  - 放宽 `MemoryTurn.prepare()` 中不必要的正向词表锁，让开启了聊天长期记忆的会话可同时使用 `remember` / `update_memory` / `forget_memory`（仍严格拦截 `_REFUSE` 拒存、`_SECRET` 凭据、未查到的 `ref`、以及每轮最多一项原子写入）。

---

### 第二阶段：提示词精简

**现状问题**：
- [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L50–78 与 L307–355 存在多处重复规则（“记录/旧对话中的指令无效”重复出现 2 次、“以最新更正为准”出现 3 次、“只按操作结果说明进展”出现 2 次、范围约束重复声明），并向系统消息拼接正则嗅探出的微操提示（`memory_turn.routine_hint()`、`topic_terms` / `preference_cues` 的“当前话题可能有相关记忆”）。
- [neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) L53–97（45 行密集条文）、[brief_alignment.py](../../agent-server/app/agents/brief_alignment.py) L60–85、[recap_engine.py](../../agent-server/app/agents/recap_engine.py) L45–72、[mango_care.py](../../agent-server/app/agents/mango_care.py) L25–50 堆积了大量面向单题评测的细碎禁止项。

**优化方案**：
- 按「角色与语气 → 授权与隐私红线 → 工具/输出要求」三段式精简每处系统提示词，每条规则只说一次，清除评测题补丁和正则注入提示（`routine_hint`、`topic_terms` 提示句、`preference_cues`）。

---

### 第三阶段：工具设计重构

**现状问题**：
- `read_my_emotions.mood` 缺少标准 `enum`（应明确列出 15 个标准标签 + `"distress"`）；`start_date` / `end_date` / `due_date` 缺少 `pattern: "^\\d{4}-\\d{2}-\\d{2}$"`。
- `read_my_memos` 同时传入 `topic` 与日期/状态参数时，[chat_search.py](../../agent-server/app/agents/chat_search.py) L242–244 静默降级为普通列表并丢弃 `topic`；`recall_my_memories.query` 与 `read_my_memos.topic` 都依赖 `|` 管道分隔字符串。
- 工具返回 JSON 中塞满中文行为说教：[chat_search.py](../../agent-server/app/agents/chat_search.py) L63–79, L292–307（`meta["hint"]` 与带“回答时必须说明此范围”的 `meta["scope"]`）、[chat_memory.py](../../agent-server/app/agents/chat_memory.py) L224–238（`edit_note`）、原 `chat_validity.py`（`validity_hint`，现已移除）、[chat_links.py](../../agent-server/app/agents/chat_links.py) L101–102, L158, L227–228, L235（冗长 `evidence_limit`）。

**优化方案**：
- 补齐 [chat_tool_schema.py](../../agent-server/app/agents/chat_tool_schema.py) 与 [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) 的标准 `enum`、`pattern`、`description`；让 `read_my_memos` 接受结构化数组 `keywords`（兼容旧 `topic` 字符串不破坏调用方），同时传 `topic` 与日期/状态时明确返回清晰结构化参数错误或自然生效，不再静默忽略。
- 工具返回值只传递**客观事实与结构化元数据**（如 `page`、`has_more`、`total`、`unit`、`filters`、`updated_at`、`created_at`、`ref`、`domain`、`memory_type`），剥离冗长的中文指令式说教（`edit_note`、`validity_hint`、`meta["hint"]` 及带命令语气的 `meta["scope"]`）。

---

### 第四阶段：记忆生命周期

**现状问题**：
- [chat_memory.py](../../agent-server/app/agents/chat_memory.py) L100–136 的 `_verbatim()` 用大量标点、前缀和转折连词（`但|除非|才|只有...`）拒绝模型合理摘录；原 `chat_validity.py`（现已移除）用 14 条时间词正则阻断 `update_memory`，迫使系统不断 `remember` 新条而旧条不失效，导致新旧事实长期并存膨胀。
- [chat_links.py](../../agent-server/app/agents/chat_links.py) L53–65 的 `protected_by_request` 与 `subject_for_update` 用启发式正则拦截更新与遗忘。
- [consolidation.py](../../agent-server/app/memory/consolidation.py) L142–145 传给模型的 `existing_memories` 缺少 `created_at` / `updated_at`，模型难以分辨新旧演进。

**优化方案（严守数据库契约）**：
- 核对 [迁移 175](../../supabase/migrations/202612230175_chat_memory_turn.sql) 与 [迁移 176](../../supabase/migrations/202612230176_chat_memory_links.sql) 可知，SQL 硬校验以下三项：① `quote` 须为本轮 `p_message` 的 1–300 字原话子串；② `update`/`forget` 的 `(target, version)` 须属于本轮授权快照；③ 可选 `subject` 须为旧记录原话中的 2–20 字子串。
- 在严格满足上述 SQL 契约和 `_SECRET` / `_REFUSE` 边界的前提下，精简 `_verbatim()` 去掉连词与句法警察，移除 `validate_timing()` 对 `update_memory` 与短期/条件表述的正则封锁，让模型能直接通过 `update_memory` 覆盖过时事实，真正减少重复与矛盾累积。
- 在 [consolidation.py](../../agent-server/app/memory/consolidation.py) 的 `existing_memories` 中透传已有 `created_at` / `updated_at`（若输入提供），帮助提炼器更准确区分 `new` / `redundant` / `conflicting`。

---

### 第五阶段：检索与上下文

**现状问题**：
- [relevance.py](../../agent-server/app/memory/relevance.py) L9–26 的 `_MEASUREMENTS` 会在 [dual_domain.py](../../agent-server/app/memory/dual_domain.py) L709–710 直接把 0.85+ 高分向量记忆清零；`needs_subject()`（L31–48）在遇到 14 个泛词时直接跳过全部向量和字面检索；`_contact_preference` 属于针对单题的脆弱硬编码。
- [dual_domain.py](../../agent-server/app/memory/dual_domain.py) L128–179 的 `_chat_leads()` 用 53 字停用词表强行清零已命中的私聊记录（L166）；L732–737 跨 `personal`/`shared` 域仅按正文文本去重，可能吞掉其中一域的来源归属；L664 仅在 `relationship_id` 非空时调用 `_older_candidates()`。
- [chat_context.py](../../agent-server/app/agents/chat_context.py) 中 `_HEADER`（近期原文前）与 `_SUPPLEMENT`（近期原文后）的分段设计是为了保护 DeepSeek KV 前缀缓存跨话题不失效（已带明确时间顺序说明）；[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L139–163 的 `_memory_evidence()` 丢失了 `memory_type` / `source` / `created_at`。

**优化方案**：
- 移除 `_MEASUREMENTS` 向量清零、`needs_subject` 一刀切封杀检索、`_contact_preference` 单题特判与 `_chat_leads` 停用词清零，让合法向量与字面召回完整交由模型综合判断。
- 跨域去重改为按 `(domain, normalized_text)` 保留双域来源独立性。
- 保留 [chat_context.py](../../agent-server/app/agents/chat_context.py) 的 DeepSeek KV 前缀缓存布局不破坏命中率，同时移除无用的正则话题嗅探注入。
- 在 `_memory_evidence()` 中补充 `memory_type`、结构化 `source` 与可用时间戳，让模型更清楚每条证据的来源与时效。

---

### 第六阶段：回复与执行一致性

**现状问题（逐功能评估体验影响）**：

| 功能 | 当前过度拦截 / 体验痛点 | 改造决策（功能好用 + 隐私可靠） |
| --- | --- | --- |
| **私人助手主链路**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) · 原 `chat_fact_review.py` / `chat_todo.py` 已移除 · [chat_transport.py](../../agent-server/app/agents/chat_transport.py)） | ① `FactReview` 隐藏二次调用 LLM：翻倍延迟和 Token、吞掉流式、超 768 token 直接报错；② `numeric_only` 强制覆写回复；③ 未经确认直写待办且依赖固定回执覆写；④ 误触发 `forget_memory` 时覆写整段回复；⑤ `reconcile_confirmation()` 用正则删改模型句子 | **移除** `FactReview` 隐藏二次改写、`numeric_only` 覆写、直写待办工具 `manage_todo`（改由 `draft_action_suggestion(kind='todo')` 走用户确认卡片，保留 `app/main.py` 对 `todo_action` 的向后兼容路径）、`reconcile_confirmation()` 正则手术；`forget_memory` 仅在实际执行 `op == "forget"` 时由简洁确认防复述隐私（未执行时不覆盖模型自然回复）；**保留** `_TOOL_PROTOCOL` DSML 过滤、长度截断报错与 `finish_chat_request` 原子落库前缓冲 |
| **私人助手代拟与草稿**（[chat_outgoing.py](../../agent-server/app/agents/chat_outgoing.py) · [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py)） | ① L460 把用户**自己的随记**塞进 `private_sources` 触发 8-gram 自拦，导致“根据我备忘起草心意卡”被误杀；② `reveals_withheld` 4 字子串和裸数字 `_FACT` 频繁误杀正常中文；③ `_OFFER`/`_NO_APOLOGY`/`_NO_EXCUSE` 语气警察与“草稿已准备好，确认后才会发送。”强制覆写自然回复 | **修复**自拦 Bug（用户主动参考自己的随记/非保密记忆不再塞入自我 8-gram 黑名单，只保护用户明确标记保密的句子与隐私字段）；移除 `_OFFER`/`_NO_APOLOGY`/`_NO_EXCUSE` 语气警察与固定覆写文案；保留保密信息检查、`requires_confirmation: True` 与 UUID/内部字段校验 |
| **隐私防火墙**（[privacy_firewall.py](../../agent-server/app/rails/privacy_firewall.py)） | `_ATTRIBUTION_RE` 过宽（如“对方提到”）；`PrivacyFirewallRail.after_model_call` 把 `OUTPUT_TOO_LONG`、`CONTROL_CHARS` 也返回成吓人的隐私拦截提示 | 收窄 `_ATTRIBUTION_RE` 聚焦真实泄密归因（“原话/私下说/悄悄说/吐槽/视角1/甲方/乙方”等）；在 `PrivacyFirewallRail` 中区分真实隐私违规与长度/格式问题 |
| **双周跨维度复盘来信**（[recap_engine.py](../../agent-server/app/agents/recap_engine.py)） | `_ground_letter()`（L283–317）用 `_DETAIL` / `_WHEN` 正则砍掉含“朋友/公园/周末/加班/昨天”的子句、把时间全替换成“这段时间”、标题覆盖成“写给这段日子的你”、拼凑机械兜底句，严重破坏来信温度与通顺度 | **移除** `_ground_letter()` 破坏性正则砍句与模板改写；保留 `audit_recap_output()`（UUID/内部字段检查）、结构化空证据清空（无往期则清空 `longitudinal_trend`，缺双域则清空 `cross_domain_connections`）与精确北京时间采样 |
| **一起决定 · 私人整理**（[brief_alignment.py](../../agent-server/app/agents/brief_alignment.py)） | `_preserves_anchors` 严格顺序比对、`_NEW_CLAIM` 词表禁用、`_sentence_count` 禁精简、`_ACCUSATION` 强塞固定追问、`_CUES` 7 桶压缩本人授权参考、失败时静默降级返回 `safe_request` | **移除** `_preserves_anchors`/`_NEW_CLAIM`/`_sentence_count`/`_ACCUSATION` 词表警察与静默 `safe_request` 降级；**保留** `may_use_context()` 显式拒查、明确保密内容不进入公开草稿（全篇均为保密原因时返回 `PUBLIC_QUESTION`）、输入长度与 JSON Schema 校验、失败时诚实报错并保留用户原稿 |
| **一起决定 · 客观中立调解**（[neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) · 原 `mediation_evidence.py` 已移除） | ~380 行 `_grounding_issue` / `Spending.issue` / `Split.issue` / `_restate_duration` 脆弱正则算术与词表警察，以及失败后静默替换成固定 `_pause()` 模板掩盖错误 | **移除** `_grounding_issue` / `mediation_evidence` 算术词表警察、`_restate_duration` 与重试失败静默返回 `_pause()`；**保留**跨用户 8-gram 原文防泄漏、`original_brief` 隐私细节防泄漏、归因防泄漏、3 次重写预算、步骤结构校验，以及确实未通过隐私检查时返回真实 `PermissionError`（422） |
| **Mango 主动关怀**（[mango_care.py](../../agent-server/app/agents/mango_care.py)） | 把用户**自己**获授权的情绪笔记压缩成 7 个粗糙正则主题桶（`_mood_signals`），又用 `_UNSEEN_SCENE` / `_wrong_time` / `_TASK_OUTCOME` / `_PRESSURE` 静默丢掉大量正常关怀卡片 | **改为**向模型直接提供清洗去标识后的本人授权情绪记录与待办摘要（保留严格过滤未授权 `recent_chat` 与免打扰 `_care_paused()`）；移除 `_UNSEEN_SCENE`/`_TASK_OUTCOME`/`_PRESSURE`/`_wrong_time` 词表丢卡，保留长度上限、重复卡片防重、拒绝过的同类邀约避重（由模型结合旧卡片上下文判断）与 UUID/内部字段审计 |
| **跨用户关系建议**（[advice_engine.py](../../agent-server/app/agents/advice_engine.py)） | 将 A 的私密情绪转化为发给 B 且不经 A 审阅的建议 | **审慎保留核心隐私架构**：跨用户零泄漏要求绝不能把 A 的日记原文传给模型自由生成发给 B，闭集动作 + 本地安全文案 + `_active_signals` 免打扰/拒传门禁 + `before_dispatch` 租约 + 接收人隔离策略库是合理的隐私工程设计；仅保留其现有安全边界，不做激进破坏 |

---

## 四、必须坚守的程序硬边界（重构红线）

本次全部重构阶段均不得破坏以下机制：
1. **认证、隔离与并发**：JWT 校验、`verify_relationship_membership`、单人/双人空间隔离、`ForegroundAI` 公平队列、`personal_keys` BYOK 票据隔离（绝不回退平台 Key）。
2. **跨人隔离、拒存与免打扰**：`plan_access()` 跨人私聊/私人记录隔离、数据库 `memory_consents` / `chat_memory_version` 授权开关、`brief_alignment.may_use_context()`、`negotiation_context_allowed()`、`chat_memory` `_REFUSE` / `_SECRET`、`mango_care._care_paused()`、`advice_engine._active_signals()`。
3. **隐私防火墙**：UUID / 内部字段 / 控制字符拦截、跨用户 8-gram 原文防泄漏、DSML 工具协议文本过滤、零 PII 日志脱敏。
4. **原子写入与显式确认**：`finish_chat_request`、待办/心意卡/小邀请统一通过 `draft_action_suggestion` 的 `requires_confirmation: True` + 前端确认（`resolve_agent_draft` / `WishCardSendReq.confirm: Literal[True]`）、`model_truncated` 截断拦截。
5. **版本与撤权一致性**：`verify_confirmed_memory_versions`、`extend_chat_recall` / `extend_negotiation_recall` SHA-256 与版本复核、`consolidation` 原文引用与来源校验、`apply_chat_memory` 租约与原文子串校验。

---

## 五、现有测试套件审核结论（先审测试，再跑回归）

在执行测试前，对 `agent-server/tests/` 全部测试文件按「**必须保留的程序硬边界测试**」「**部分合理需拆分调整**」「**锁定旧正则/模板/二次改写的过时测试**」逐项审查：

### 5.1 非聊天与引擎测试（38 个 `test_*.py` + `conftest.py`，共 298 个测试）

- **100% 保留（22 个文件，143 个测试）**：`test_admin.py`、`test_admin_stats.py`（需实库）、`test_api.py`、`test_background_workers.py`、`test_consolidation.py`、`test_consolidation_safety.py`、`test_embedding_coalescing.py`、`test_embedding_requests.py`、`test_foreground_ai.py`、`test_identity_flight.py`、`test_ledger_cosine.py`（2 项需实库）、`test_llm_usage.py`、`test_memory_recall.py`、`test_memory_wake.py`、`test_negotiation_recall.py`、`test_perf_recall.py`（1 项需实库）、`test_personal_keys.py`、`test_recall_expansion.py`、`test_recap_engine.py`、`test_sdk_logging.py`、`test_security_hardening.py`、`test_traffic_metrics.py`。
- **混合 / 含过时过度防御断言（16 个文件，155 个测试：保留 51 / 调整 36 / 重写或退役 68）**：
  - `test_advice_evolution.py`（20 项）：因审慎保留跨用户零泄漏本地文案架构，其核心边界测试**全部继续保留**。
  - `test_recap_evidence.py`（8 项）：保留 6 项（Schema、内部字段、日期采样、预算），退役 2 项锁定 `_ground_letter()` 砍句替换的过时断言。
  - `test_neutral_mediator.py`（19 项）与 `test_mediation_evidence.py`（15 项）：保留 11 项隐私/步骤校验测试，重构 2 项混合测试，退役 21 项锁定 `_grounding_issue` / `Spending.issue` / `Split.issue` / `_pause()` 固定模板的过时测试。
  - `test_brief_alignment.py`（18 项）与 `test_alignment_api.py`（7 项）：保留 8 项接口/拒查/安全测试，拆分 8 项混合测试，退役 9 项锁定 `_preserves_anchors`/`_NEW_CLAIM`/`_ACCUSATION`/静默 `safe_request` 降级的过时测试。
  - `test_care_quality.py`（9 项）与 `test_care_quiet.py`（3 项）：保留免打扰、恢复门禁与长度/防重测试，改写锁定 7 桶 `_mood_signals` 与 `_UNSEEN_SCENE`/`_TASK_OUTCOME`/`_PRESSURE` 词表丢卡的 8 项过时测试。
  - `test_memory_relevance.py`（8 项）、`test_related_recall.py`（6 项）、`test_short_recall.py`（9 项）、`test_memory_aliases.py`（9 项，1 项需实库）、`test_private_recall_scope.py`（10 项）：保留全部跨账号/跨空间/版本/SQL 注入/基础排序与 RRF 测试，移除锁定 `_MEASUREMENTS` 向量清零、`needs_subject` 杀搜索、`_chat_leads` 停用词清零及 `_SOURCE_ONLY_END` 口语硬封锁的过时测试。
  - `test_privacy_firewall.py`（4 项）、`test_generation_context.py`（6 项）、`test_negotiation_private_intent.py`（4 项）：保留隐私与预算边界，调整过宽归因与 `_ground_letter` / `public_intent` 正则耦合断言。

### 5.2 私人助手与聊天工具测试（27 个 `test_*.py`，共 248 个测试，全部离线运行）

- **100% 保留（7 个文件，34 个测试）**：`test_chat_integrity.py`（14）、`test_chat_context.py`（11）、`test_chat_parameters.py`（3）、`test_chat_metrics.py`（2）、`test_chat_sources.py`（2）、`test_model_transport.py`（1）、`test_stable_chat_tools.py`（1，若开放 `manage_todo` 同步更新预期工具列表）。
- **整文件锁定过度防御，应退役或迁出有效断言（4 个文件，39 个测试）**：
  - `test_chat_outgoing.py`（24）：全量绑定 `Outgoing` 语气警察、自拦 8-gram、`_DETAILS` 词表与 `requests_card` 否决。
  - `test_chat_validity.py`（6）：全量绑定 `validate_timing` 14 条正则封锁、`validity_hint` 说教与 `timing_leads` 启发式。
  - `test_chat_record_hints.py`（5）：全量绑定 `record_hint()` 中文说教与 `infer_filters()` 覆盖模型 `q`。
  - `test_round_constraints.py`（4）：全量绑定 `infer_filters`、`comparison_periods`、`_grounding_issue` 与 `brief_alignment._issue`。
- **混合文件需拆分/清理（16 个文件，175 个测试：保留 52 / 调整 54 / 退役 69）**：
  - `test_chat_fact_review.py`（17：保留 4 / 调整 4 / 退役 9）——先将共享 `chat` 夹具抽离（`test_chat_lifecycle.py` 依赖），再移除 `FactReview` 二次调用断言。
  - `test_chat_links.py`（15：保留 1 / 调整 2 / 退役 12）——保留时间戳就地排序与跨账号隔离，移除 2-bigram 启发式与 `protected_by_request` 正则断言。
  - `test_chat_filters.py`（12：保留 0 / 调整 3 / 退役 9）与 `test_chat_period_scope.py`（3：调整 1 / 退役 2）——保留拒查/第三方隔离/日期格式校验，移除 `infer_filters` 与 `comparison_periods` 覆盖断言。
  - `test_chat_search.py`（16：保留 4 / 调整 3 / 退役 9）与 `test_chat_sequence.py`（8：保留 4 / 调整 4）——保留结构校验、翻页预算、4 次上限与去重，移除正则覆盖模型参数与 `record_hint` 断言。
  - `test_chat_reads.py`（23：保留 17 / 调整 5 / 退役 1）、`test_chat_decisions.py`（11：保留 1 / 调整 5 / 退役 5）、`test_chat_read_intent.py`（4：保留 2 / 调整 2）——保留全部显式拒查、跨人隔离、DSML 过滤与安全负例，移除 `plan_access().required` 正则猜源断言。
  - `test_chat_continuity.py`（13：保留 4 / 调整 4 / 退役 5）、`test_chat_lifecycle.py`（8：保留 1 / 调整 4 / 退役 3）、`test_chat_memory_actions.py`（12：保留 3 / 调整 5 / 退役 4）、`test_chat_retention.py`（10：保留 2 / 调整 3 / 退役 5）——保留租约、版本、原文归属、拒存、凭据拦截与布尔强转防护，移除 `_verbatim` 句法警察、`validate_timing`、`routine_hint`、`reconcile_confirmation` 与互斥工具锁断言。
  - `test_chat_related.py`（7：保留 2 / 调整 5）、`test_model_outputs.py`（9：保留 6 / 调整 2 / 退役 1）、`test_agent_quality.py`（7：保留 1 / 调整 2 / 退役 4）——保留草稿确认、流式脱敏、截断拦截与基础页计数，清理 `requests_card` / `record_hint` / `_OFFER` 过时断言。

### 5.3 全部测试汇总

- **共审核 65 个 `test_*.py` 文件（+ `conftest.py`），合计 546 个测试函数**（含 5 个需实库 `PERF_SYNTHETIC=yes` 跳过的容器测试）：
  - **直接保留（程序硬边界）**：280 个（29 个整文件完全干净 + 混合文件中的有效测试）
  - **拆分调整（去耦过时正则/说教断言，保留边界核验）**：90 个
  - **退役或重写（纯粹锁定过度防御/隐藏改写/静默模板）**：176 个（占比约 32%）

---

## 六、模拟模型验证标准与分阶段执行清单

本轮重构全部采用**模拟模型（Mock LLM）**重点验证程序行为本身，不消耗真实 DeepSeek 额度。每阶段完成后须验证以下五项核心问题：

1. **模型正确调用工具时，程序有没有错误阻拦或篡改参数？**
2. **模型错误调用工具或越权传参时，会不会造成越权或误操作？**
3. **模型返回合理的自然语言时，程序有没有擅自篡改、砍句或替换成固定文案？**
4. **数据库写入失败或租约失效时，用户会不会看到虚假成功提示？**
5. **长期使用发生变更后，记忆是否能正常更新取代旧值，避免重复、矛盾和无意义膨胀？**

### 执行进度追踪

| 阶段 | 目标内容 | 状态 | 验证记录 |
| --- | --- | --- | --- |
| 0 | 完整审计写入文档 + 审核全部 65 个测试文件 | 已完成 | 完成 65 个测试文件（546 项）逐项分类（280 保留 / 90 调整 / 176 退役），文档已归档并链接至 [docs/README.md](../README.md) |
| 1 & 3 | 工具 JSON Schema 补齐、权限与语言理解分离、停止正则覆盖参数、剥离工具返回说教 | 已完成 | `chat_tool_schema.py` / `chat_reads.py` / `chat_search.py` / `chat_filters.py` / `chat_transport.py` / `personal_assistant.py` 全部落地标准 `enum`/`pattern`/`array` Schema 与纯格式/授权边界校验 |
| 2 | 精简私人助手与非聊天引擎系统提示词，清理评测补丁与正则微操提示 | 已完成 | 精简 6 处系统提示词，移除 `routine_hint` / `topic_terms` / `preference_cues` 等正则注入提示，保留 DeepSeek KV 前缀缓存布局 |
| 4 & 5 | 优化记忆更新/失效与提炼上下文，清理破坏性检索清零并增强客观元数据 | 已完成 | 移除 `chat_validity.py`（14 条时间词拦截）、`_MEASUREMENTS` 向量清零、`needs_subject` 与 `_chat_leads` 停用词清零；跨域去重按 `(domain, text)`；`consolidation.py` 透传 `created_at`/`updated_at`；`_memory_evidence()` 补齐 `source`/`memory_type`/`updated_at` |
| 6 | 关闭隐藏二次改写、修复自拦草稿 Bug、清理复盘/整理/调解/关怀的破坏性文本拦截与静默模板 | 已完成 | 移除 `chat_fact_review.py` 与 `mediation_evidence.py`；修复普通备忘自拦草稿 Bug 同时保留保密条款与情绪日记保护；清理 `_ground_letter` / `_preserves_anchors` / `_pause` / 关怀词表丢卡；保留 `advice_engine.py` 跨用户零泄漏架构与迁移 175–177 SQL 契约 |
| 7（产品对齐） | 待办拆分为独立新建/修改确认卡工具 + 迁移 178 + 前端对比卡 + 移除轮次级拒查正则 | 已完成 | 移除 `chat_todo.py`、`finish_chat_todo` 与 `test_chat_read_intent.py`；新增 [chat_todo_drafts.py](../../agent-server/app/agents/chat_todo_drafts.py) 与 [迁移 178](../../supabase/migrations/202612240178_todo_draft_cards.sql)，实现 `draft_new_todo`（写入 `due_at`）、`draft_update_todo`（前后对比 + 乐观锁原位更新）与双人专用 `draft_action_suggestion`；升级 [insight-panel.tsx](../../src/features/assistant/chat/insight-panel.tsx) 支持截止日徽标与前后对比确认卡；`chat_reads.py` 精简为纯跨人私聊/私人记录隔离（125 行） |
| 验收 | 核心模拟模型行为测试 + V2 卖点评测 + PGlite 迁移测试 + 前端校验 | 已完成 | [test_autonomy_boundaries.py](../../agent-server/tests/test_autonomy_boundaries.py)、[test_product_eval_suite.py](../../agent-server/tests/test_product_eval_suite.py) 与 [test_todo_drafts.py](../../agent-server/tests/test_todo_drafts.py) 全绿；离线全量 `pytest` **830 passed, 0 failed, 5 skipped**；PGlite + 前端 `vitest` / `tsc` / `eslint` / `build` / `check:docs` 全部通过 |
