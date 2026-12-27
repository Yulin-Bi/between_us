# 知间（Between Us）全链路大模型 & 向量 API 深度审计与整改追踪

## 当前整改进度

2026-12-21 按第 32 阶段正式版 `p32-32d8f217` 和数据库版本 168 更新协商项，其余沿用第 31 阶段复核结论。原始 10 项中，**6 项已达到主要验收目标，4 项仍有子项待处理或明确保留原行为**。下文第一至第三节保留 12 月 19 日的审计快照，其中的缺陷、调用次数和代码行号不代表当前版本。

| 编号 | 结论 | 已核实的行为及剩余边界 |
| --- | --- | --- |
| 1 向量量纲与时间衰减 | 已完成 | [向量适配器](../../agent-server/app/memory/pgvector_adapter.py)使用原始余弦并限制在 −1 到 1，正交向量的相似度为 0。[召回](../../agent-server/app/memory/dual_domain.py)按语义分过滤，时间衰减参与排序。保留负相似度，不再映射到 0.5。 |
| 2 聊天参数、缓存与异常 | 已完成，采用替代方案 | [模型配置](../../agent-server/app/llm.py)在平台和个人密钥路径下生效。工具名稳定，实例编号独立。第 30 阶段把聊天输出上限调至 4,096。保留最后一轮生成，拦截 SDK 错误和长度截断，草案再次检查。缓存命中率受真实前缀影响，不承诺固定比例。 |
| 3 关系建议约束 | 已完成，采用替代方案 | [150](../../supabase/migrations/202612190150_advice_delivery_actions.sql)允许轻声问候。[建议引擎](../../agent-server/app/agents/advice_engine.py)仅允许选择允许动作或放弃，文案及命中规则由本地生成。原建议中的模型重写与反思器排序已不属于正式生成路径。 |
| 4 关怀触发 | 已完成 | [159](../../supabase/migrations/202612200159_care_quiet.sql)覆盖疲倦、哭泣、愤怒等信号，未完成待办可独立触发。考虑北京时间和至多三张历史卡片的类型、状态与主题。加入免打扰、已恢复、拒绝相似邀约与无据场景检查。 |
| 5 协商输入和断线处理 | 部分完成 | [152](../../supabase/migrations/202612200152_generation_context.sql)和[协商引擎](../../agent-server/app/agents/neutral_mediator.py)提供议题、符合条件的旧提案及中文沟通偏好。修改意见限 600 字并参与隐私检查。增加金额口径校验。[请求处理](../../agent-server/app/main.py)仍监听断开，整轮限时 100 秒。未改为认领后脱离连接，未落实原提议的单次 35 秒限制或多片段一次纠正。 |
| 6 周期回顾 | 已完成，采用替代方案 | [166](../../supabase/migrations/202612200166_review_evidence.sql)和[回顾引擎](../../agent-server/app/agents/recap_engine.py)按生活与情绪分主线，只用同主题往期信件。使用北京时间、临时空间代号、实际完成时间，资料上限 9,600 Token。关联和合并结果都检查，模型不署名。可发现常见无依据场景，不能保证涵盖全部更正。 |
| 7 私人助手上下文与密钥 | 部分完成 | [助手](../../agent-server/app/agents/personal_assistant.py)区分个人和双人空间，按北京时间解析日期，支持未完成条件和续页。工具单独标注可用的记忆更新时间，拒查覆盖更多口语词序。[密钥票据](../../agent-server/app/personal_keys.py)增加单进程内跨会话的每账号 16 份上限。保留默认按创建时间列出、空记忆按要求检索的行为，未对所有提示追加每日时间。 |
| 8 记忆冲突、进度更新和提取 | 部分完成 | [一次提炼与比较](../../agent-server/app/memory/consolidation.py)返回新增、重复或冲突，用户决定是否替换，模型不能删除。模型输入不再带空聊天数组。[155](../../supabase/migrations/202612200155_todo_portrait_progress.sql)和[157](../../supabase/migrations/202612200157_agreement_vector_reuse.sql)允许按条件复用，保留版本和撤权校验。没有把所有短心意卡一律剔除，未确认各类共同事实均带完整步骤摘要。 |
| 9 接收方反馈隔离 | 已完成 | [149](../../supabase/migrations/202612190149_recipient_advice_playbook.sql)隔离接收人和空间。[165](../../supabase/migrations/202612200165_advice_feedback_learning.sql)在投票事务内更新偏好，重放不重复计数，改票后撤销无支持的标准偏好，不另发模型请求。 |
| 10 向量复用 | 部分完成 | [151](../../supabase/migrations/202612200151_extend_chat_recall.sql)支持从 32 条之外补召回并复核权限。[154](../../supabase/migrations/202612200154_negotiation_recall.sql)支持按公开议题召回同空间共同事实。建议和关怀仍按授权后的最少信号生成，不额外注入私人记忆。跨来源比较仍使用有界候选，未实现四个引擎全库检索。 |

### 第三十二阶段的协商验收

| 步骤 | 复现与改动 | 验收依据 |
| --- | --- | --- |
| 32.1 复现 | 先开分享再改字会沿用之前的分享选择。拒绝见面的案例连续三次生成失败，另有合计预算被当成人均、无依据指定时刻等问题 | 同一对合成账号分别查本人与对方视图。真实模型用相同的冲突、等待、金额和保密场景重放 |
| 32.2 私人整理 | [Mango](../../agent-server/app/agents/brief_alignment.py)先给本人可编辑的表达，诉求不清最多追问一次。可跳过、改回原稿或直接提交 | 整理本身不写协商记录。失败保留原文。补充内容可进入确认稿，问答不单独保存 |
| 32.3 双稿与分享 | [迁移 167](../../supabase/migrations/202612210167_negotiation_editions.sql)按版本保留本人原稿和确认稿，相同稿合并显示，旧记录只显示已保存的内容 | 默认不分享。预览后可分享一稿、切换或撤回。再改文字清除选择。服务端核对版本和修订号 |
| 32.4 默认参考 | 点整理时自动参考本人可用画像、近 7 天生活和本空间情绪，无额外开关或确认。[迁移 168](../../supabase/migrations/202612210168_private_alignment_input.sql)限制来源，生成前后复核授权和版本 | 每类至多 4 条，情绪只取标签。服务端提炼至多两条通用提示，私人记录原文不拼入外部模型请求。本人明确拒查时不读这些记录 |
| 32.5 共同提案 | 用双方提交稿、符合授权的共同事实和有限偏好生成建议。修复仅拦长句时仍可能复述短保密原因的问题 | 复测未出现要求保密的换工作信息，保留两人合计 120 元、外出最多 30 分钟。遇到明确拒绝且反复生成不合格时可返回预设的暂停建议 |
| 32.6 手机操作 | [编辑](../../src/features/negotiation/brief-editor.tsx)、[分享和回看](../../src/features/negotiation/brief-sharing.tsx)沿用协商页样式 | [浏览器测试](../../tests/e2e-memory/negotiation-alignment.spec.ts)覆盖本人回看、旧记录、改稿、切换分享、失败恢复。公网双账号完成协商并打开只读共识 |
| 32.7 验收 | 前端单元测试 659 项、六组浏览器用例 212 项、隔离镜像后端 824 项通过 | 正式库备份隔离恢复及兼容回退、网页往返切换、公网实测与清理见[运维记录](../operations/DEPLOYMENT_AND_OPS.md) |

发布前最后一轮真实模型抽样使用合成输入。4 组调解耗时 2.0 至 4.4 秒，含重试共 5 次请求，输入 5,282、输出 992 Token。4 组私人整理加 1 次补充，含重试共 6 次请求，输入 3,532、输出 138 Token。两类请求均无截断。数字仅代表该轮模型调用，未计公网操作和排队，不外推到长期准确率或费用。

**边界**　本人输入的原稿和补充会用于整理。主动分享原稿会让对方看到原文，撤回只影响之后的读取。默认参考通过有限线索影响表达，不能保证每条近况都被采用。自动检查无法识别所有隐含私密信息。第 5 项的生成中断恢复、多人盲评及 Android 真机仍待验证。

### 第三十一阶段的八项验收

先在隔离环境重放，再发布 Agent 和网页。数据库没有新增迁移。以下是本轮已复现并修正的行为，场景细节见[回归清单](../REGRESSION_TESTS.md)。

| 专项 | 复现结果与处理 |
| --- | --- |
| 新用户 | 首次初始化失败后原来要刷新页面。现在失败可原地重试，正常空响应和并发访问不会重复初始化。空白空间名显示中文提示。邀请撤销后即使补读失败也清除旧码。 |
| 私人助手 | “不要从长期记忆里找答案”等词序原来未拦截。模拟半年记录还发现，交换新旧时间后模型拿到完全相同的材料。现在按来源执行拒查，向模型标注可核实的账本更新时间，并要求区分事件时间与更正，不以得分直接判断偏好。 |
| 双人流程 | 模拟提交成功后丢响应，同一表单再次发起后由两条议题降到一条。异地草稿冲突保留本地内容，选版本后再授权。双方同意后直达只读协商共识。 |
| 弱网 | 恢复提示不再遮挡历史加载重试，收回旧输入前保护新草稿。回顾完成后刷新列表，权限读取失败可重试。 |
| 隐私与账号 | 合成账号在会话存储先变化时复现了错用身份。邀请、关闭空间、改名、个人及共享记忆查询和操作绑定发起账号。个人 Key 按近期使用淘汰，跨账号测试覆盖拒绝、撤销和过期。 |
| 手机交互 | 320 和 375 宽、浅深色及 300 高的短屏模拟中，Key 连接错误可见，聚焦输入保持可达，弹窗支持键盘循环及退出。 |
| 长期使用 | 合成 365 天、1,555 条记录，五组筛选共 159 页，顺序与对照一致。写入待办后，每组随记缓存误入记录从 2 条降至 0。 |
| 工程维护 | 原类型检查漏掉 21 个已有测试和配置文件，现纳入全部 tests 下的 TypeScript 文件。记忆浏览器测试显式指定模拟 Agent。 |

验收时前端 649 项通过，浏览器六组共 200 项通过。后端本地 756 项通过、4 项容器专用测试跳过，隔离候选镜像 760 项全部通过。候选镜像连接真实模型并提供合成记忆，拒查为 0 次读取，允许查询时读取 1 次并回答更正后的茉莉花茶。此项单样本验证不等于整体采用率。

公网两名专用账号完成登录、创建与凭码加入、私密笔记、助手和协商共识。另一成员查不到笔记及私聊回复，明确拒查的回复没有记录读取工具。测试账号和关联数据已清理。详见[正式发布记录](../operations/DEPLOYMENT_AND_OPS.md)。未验证 Android 真机、真实邮件送达、个人付费 Key 或所有自然语言表达。后续见[路线图](../ROADMAP.md)。

### 第三十阶段后的补充验收

2026-12-20 已在香港正式环境发布。数据库保持 166。隔离恢复、网页切换和回滚演练均通过。最终镜像 735 项测试通过，前端 640 项、管理后台 8 项、手机视口 96 项通过。正式管理接口返回 0 批已到发送时间、2 条等待。公网 390 和 1,366 像素视口下的登录恢复状态都只有一份提示文字。详情见[发布和回滚记录](../operations/DEPLOYMENT_AND_OPS.md)。

- 后台区分等待条件、后续窗口和已到发送时间的来源。按北京时间计算首个可处理窗口，重试期和已使用的窗口不重复计时，每个账号与空间一批最多十条。来源表权限不足时不报告虚假的零值。只影响统计及提醒，不改发送策略。
- 网页七种加载样式均使用一个状态区域和一份屏幕阅读器文本，装饰图形不参与朗读。浏览器无障碍树和页面测试不能代替真机读屏验证。
- 当时未改变模型提示、用量预算或数据库结构。原清单中保留的建议不能作为开启更多私人记录访问的依据。后续票据上限和恢复场景的进展见第三十一阶段。

## 原始审计依据

> **审计日期**：2026-12-19 ｜ **审计范围**：`agent-server/app/` 全量 LLM / Embedding 调用点 + 对应 `supabase/migrations/` SQL 门禁与前端触发点。
> **审计维度**：① 触发与调用粒度（Granularity & Cost）｜② 提示词与 Schema 质量（Prompts）｜③ 传给大模型的上下文信息（LLM Inputs）｜④ 向量记忆存储与召回的真实作用。
> **兼容性核验**：报告中全部整改均针对线上业务层（`agent-server/`、`supabase/migrations/`、`src/`），**不影响**已提交的 4 个 openJiuwen 上游 PR（`agent-memory#742`、`jiuwenswarm#11940`、`agent-core#4629`、`jiuwenswarm#12888`）和 11 个 Agentic Hub 生态资产。

---

## 一、全链路 API 调用总览矩阵

| # | 业务功能 | 核心源码 | 调用模型/接口 | 实际参数（线上） | 每次触发 API 次数 | 总体健康度 |
| --- | --- | --- | --- | --- | --- | :---: |
| 1 | **私人助手 Mango 对话（平台 / BYOK）** | [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) | LLM (`ReActAgent.stream`) + 可选 Embedding | ⚠️ `temp/max_tokens/thinking` 全未下发（走 DeepSeek 默认 `temp=1.0`） | 1–4 次 LLM（常用 1–2 次）+ 0–1 次 Embedding | 🔴 P0 成本/参数失控 |
| 2 | **一起决定（中立第三方调解）** | [neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) | LLM (`Workflow`) | `temp=0.35`, `max_tokens=1500`, `json_object` | 1–3 次 LLM（初稿 + 最多 2 次隐私重写） | 🔴 P0 漏传核心议题 |
| 3 | **双周跨维度复盘来信** | [recap_engine.py](../../agent-server/app/agents/recap_engine.py) | LLM (`Workflow`) | `temp=0.45`, `max_tokens=1600`, `json_object` | 1 次/封（周六生活 + 周日情绪 = **双倍调用**） | 🔴 P0 重复来信/截断错位 |
| 4 | **自进化关系建议 + 反馈蒸馏** | [advice_engine.py](../../agent-server/app/agents/advice_engine.py) | LLM (`Model` + `ACEMemory`) | 生成 `temp=0.45→0.25`；蒸馏 `temp=0.2`, `1024` | 生成 1–2 次（失败重试最多 6 次）；反馈 0–1 次 | 🔴 P0 SQL 约束崩/隐私越界 |
| 5 | **Mango 主动关怀卡片** | [mango_care.py](../../agent-server/app/agents/mango_care.py) | LLM (`Model`) | `temp=0.5`, `max_tokens=512`, `json_object` | 1 次/合格用户（11:00 / 20:00 CST） | 🔴 P0 心情枚举漏 5/7 |
| 6 | **跨来源个人记忆提炼** | [consolidation.py](../../agent-server/app/memory/consolidation.py) | LLM (`Model` + `MemUpdateChecker`) | `temp=0.2`, `max_tokens=1400` | 1–3 次/批（老用户通常 **2 次**） | 🟠 P1 冲突未删/反复重提 |
| 7 | **共享记忆提取 + 向量同步/召回** | [dual_domain.py](../../agent-server/app/memory/dual_domain.py) · [pgvector_adapter.py](../../agent-server/app/memory/pgvector_adapter.py) | **0 次 LLM**；仅 Embedding API (`LedgerEmbedding`) | DashScope v3 10 条/批（30/轮）；查询 `>=4` 字 | 写入增量批算；查询 1 次/召回工具 | 🔴 P0 量纲 Bug/仅 1 消费点 |

---

## 二、逐项功能深度审计（粒度 · 提示词 · 上下文输入）

### 1. 私人助手 Mango 对话 + 长会话 + BYOK + 隐私护栏

- **做得好的地方**：BYOK 分片密钥设计扎实（[personal_keys.py](../../agent-server/app/personal_keys.py)：AES-256-GCM 进程内存托管 + AAD 会话绑定 + 出站白名单 + 错误体脱敏）；工具查询在 SQL 层即剥离 `id`/`revision` 并记录版本依赖，撤权后事务原子拦断；[foreground_ai.py](../../agent-server/app/foreground_ai.py) 双队列公平调度 + 12 秒停滞检测设计成熟。
- **核心问题（按优先级）**：
  1. **[P0 · 粒度与成本] 每轮随机 `tool_suffix` 彻底摧毁 DeepSeek KV 前缀缓存**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L152–167）：每轮把 32 位随机 `uuid4().hex` 拼进 5 个工具名和 System Prompt，导致前缀字节 0 每次都变，**KV Cache 命中率 0%**（损失 90% 缓存输入折扣与首字延迟）。而 `openjiuwen` 内部工具注册按 `ToolCard.id` 索引、发给模型的是 `ToolCard.name`，完全不需要污染模型侧工具名。
  2. **[P0 · 参数与提示词] 绕过 `build_model_configs()`，`temperature`/`max_tokens`/`timeout`/`thinking=disabled` 全丢失**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L320–335 vs [llm.py](../../agent-server/app/llm.py) L35–62）：平台与 BYOK 对话均走了默认 `temp=1.0`、无上限 `max_tokens`（易超 8000 字落库上限），且未关闭 `deepseek-flash` 的 `thinking`（流式分支丢弃 `llm_reasoning` 却照付延迟与 Token）。
  3. **[P0 · 粒度与异常] `max_iterations=4` 耗尽或空回复时，英文错误帧被当作正常回答落库**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L330, L390–393）：未设 `on_max_iterations="final_answer"`，也未检查 `chunk_payload.get("result_type") == "error"`。
  4. **[P0 · 上下文输入] 时间衰减导致 90 天以上老记忆几乎 100% 不可召回**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L218 + [dual_domain.py](../../agent-server/app/memory/dual_domain.py) L58–73）：`decay` 下限 `0.25` 直接乘在相似度上再卡 `score >= 0.25`，75 天以上高相关记忆得分跌破 0.25 被直接丢弃。
  5. **[P0 · 隐私护栏盲区] `draft_action_suggestion` 的 `title`/`detail` 完全未经 `PrivacyFirewallRail` 审计**（[privacy_firewall.py](../../agent-server/app/rails/privacy_firewall.py) L126–153），心意卡草案可能携带未脱敏内容；且非缓冲 `stream` 模式下 chunk 先吐给浏览器、`after_model_call` 拦截后既未发 `reset` 也因 `streamed_any=True` 跳过兜底文案。
  6. **[P1 · 提示词与输入]**
     - System Prompt 缺**当前北京时间（按天注入即可，不破坏 KV 缓存）**，工具却返回原始 UTC 时间戳，无法准确回答「今晚/明天/本周待办」；
     - `"Mango 猫狗"` 陪伴空间拿到的是双人关系提示词（原 `is_solo` 分支因 `relationshipId` 必填已成死代码），真实双人空间又未告知关系类型（伴侣/朋友/室友/家人）；
     - `draft_action_suggestion` 缺 `Literal["todo", "wish_card"]` 枚举，且描述把 `detail` 说成「补充说明」，而前端（[insight-panel.tsx](../../src/features/assistant/chat/insight-panel.tsx) L201）实际拿 `detail` 当发给伴侣的心意卡正文；模型也看不到上一轮未确认草案内容，只能盲改；
     - `read_my_memos` 不过滤已完成待办且输出大量 `null` 键；用户 0 条非偏好记忆时仍暴露 `recall_my_memories` 工具白白多走一轮 ReAct；
     - `TicketStore`（[personal_keys.py](../../agent-server/app/personal_keys.py) L85）仅有全局 4096 上限，无单用户上限（单账号可刷满 8 小时内存票据池）。

---

### 2. 客观第三方调解（`一起决定`）

- **做得好的地方**：双人授权快照与版本锁原子防脏写；入参无昵称/UUID；8-gram 滑窗防泄漏替代粗糙数字正则，允许合理数字建议。
- **核心问题（按优先级）**：
  1. **[P0 · 上下文输入] 协商议题 `negotiations.topic` 从未传给大模型**（[neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) L102–136，[main.py](../../agent-server/app/main.py) L805–809）：双方只写顾虑（如「预算 500 内、不想太累」）时，模型根本不知道在决定什么事。
  2. **[P0 · 粒度与交互] 离开页面立刻中止生成，违背前端提示并白扣额度**（[main.py](../../agent-server/app/main.py) L325–336 vs [pages.tsx](../../src/features/negotiation/pages.tsx) L1064）：前端提示「你可以离开页面，稍后回来查看」，但 `_json_ai` 监听了 `http.disconnect`，切走即取消协程并回退 `READY` 且不退每日配额。
  3. **[P0 · 安全与输入] `revisionFeedback` 无长度上限且未纳入 `raw_private_texts` 防泄检测**（[main.py](../../agent-server/app/main.py) L82，[neutral_mediator.py](../../agent-server/app/agents/neutral_mediator.py) L106），同时真实 v2 修订并未把被否决的 v1 公开提案传给模型。
  4. **[P0 · 粒度与超时] 单次 90s × 最多 3 次调用超 100s 总预算，且泄漏检测每次只抓第 1 处**（[privacy_firewall.py](../../agent-server/app/rails/privacy_firewall.py) L87–99）：多处原话重叠时需逐轮发现，极易在 100s 超时 504。
  5. **[P1 · 提示词与输入]**
     - 既未禁止输出输入标签 `"视角 1"` / `"视角 2"`，也未拦截软归因（`一方希望/担心/在意`）；
     - `communication_signals` 直接传原始英文枚举（如 `no_repeated_urging`）且 Prompt 无释义；
     - Prompt 要求 3 步 `<=60` 字、Pydantic 放行 1–6 步、`main.py` 硬截断前 5 步且中段硬切片；缺当前北京时间且按 `user_id ASC` 固定排序视角 1/2。

---

### 3. 双周跨维度复盘来信（`周期回顾`）

- **做得好的地方**：发布前事务级复核所有来源修订与撤权快照；关闭某域授权时彻底不查该域；不足 4 条/60 字直接跳过不耗模型与额度。
- **核心问题（按优先级）**：
  1. **[P0 · 粒度与提示词] 周六「生活来信」与周日「情绪来信」高度重复，白花 2 倍成本**（[background.py](../../agent-server/app/workers/background.py) L524–525，[recap_engine.py](../../agent-server/app/agents/recap_engine.py) L42–62）：两封信都拉另一域并把 `scope` 覆写为 `"combined"`，跑完全相同的混合 Prompt，且周日查不到周六刚发的信，结果相隔 24 小时拿 13 天重叠数据写两封几乎一样的信。
  2. **[P0 · 上下文输入] 原始 UUID（`space`、记忆 `id`）直灌 Prompt**（[recap_engine.py](../../agent-server/app/agents/recap_engine.py) L110–138）：既浪费约 14% Token，又极易诱发模型复述 UUID 导致 `UUID_LEAK` 整单报错且无重试。
  3. **[P0 · 上下文输入] 主域升序（最旧优先）vs 辅域降序（最新优先）截断错位**（[recap_engine.py](../../agent-server/app/agents/recap_engine.py) L81–128）：活跃用户触发 1440/1260 Token 裁剪时，主域保留第 1 周丢掉第 2 周，辅域却保留第 2 周，跨维度关联直接错位；单域用户还白白浪费 60% 固定配额。
  4. **[P0 · 审计与截断] `cross_domain_connections` 绕过隐私审计，且总长超 600 字被静默整段丢弃**（[recap_engine.py](../../agent-server/app/agents/recap_engine.py) L176–179，[background.py](../../agent-server/app/workers/background.py) L540–550），而 DB 字段实际允许 1800 字。
  5. **[P1 · 提示词与运维]** Prompt 署名人设写 `Mango`，前端信纸（[reviews/pages.tsx](../../src/features/reviews/pages.tsx) L39–41）署名却是「你的狗猫」；首封信无历史来信时未指示 `longitudinal_trend` 置空；长时间停机后无上限补跑所有历史双周；待注销用户会导致 `worker_due()` 每 40 秒空转；`DreamingOrchestrator` 是未接线的死代码。

---

### 4. 自进化关系建议（`advice_engine.py`）与 Mango 主动关怀（`mango_care.py`）

#### 4A. 自进化关系建议
- **做得好的地方**：两轮推理前均调用 `check_advice_dispatch` 校验授权；4–7 字短笔记剥离心情前缀单独防泄；反馈服务端强制以 DB 权威数据覆写客户端请求，防伪造 Prompt 注入。
- **核心问题**：
  1. **[P0 · SQL 崩溃] 模型输出 `category="gentle_check_in"` 必触发 PostgreSQL CHECK 报错 `23514`**（[advice_engine.py](../../agent-server/app/agents/advice_engine.py) L65, L89 vs [202610290052_cross_user_advice.sql](../../supabase/migrations/202610290052_cross_user_advice.sql) L58）：`private.advice_deliveries.action` 约束漏掉了 `'gentle_check_in'`，每次命中报错并重试 3 轮（白烧 3–6 次调用）后丢单。
  2. **[P0 · 隐私承诺违约] `ace_advice_playbooks` 按空间共享，违背「只用于调整给你的建议」**（[feedback.tsx](../../src/features/insights/feedback.tsx) L301）：一方私密差评蒸馏出的规则既反向修改给另一方的建议，又在另一方的策略摘要里可见，且蒸馏规则未过 `audit_private_disclosure`。
  3. **[P0 · 粒度与并发] 反馈反复切换可无限刷同步 LLM，且 0-LLM 投票也占前台 8 并发槽**（[main.py](../../agent-server/app/main.py) L975–1024，[advice_engine.py](../../agent-server/app/agents/advice_engine.py) L389–402）。
  4. **[P0 · 上下文输入] 缺时间戳、缺关系类型、缺 7 天同类冷却清单、缺前置情绪极性门禁**：3 条开心/平静笔记也会每 48h 调一次模型；模型不知道哪类建议处于 7 天冷却期，生成后发布阶段被静默丢弃并消耗掉全部事件。
  5. **[P1 · Reflector 缺陷]** `existing_rules = rules[-6:]`（[advice_engine.py](../../agent-server/app/agents/advice_engine.py) L409）因 DB 降序返回而取到了**排名最低的 6 条**；去重只做精确字符串相等且无 `should_create: false` 出口；隐私重写若安全返回 `should_suggest=false` 仍会被 `audit_draft` 判 `EMPTY_OUTPUT` 炸单；`applied_rule_ids` 未与有效规则 ID 集合求交集。

#### 4B. Mango 主动关怀
- **做得好的地方**：冷静防打扰门禁严密（24h 评估冷却 + 72h 卡片冷却 + 未回应邀请阻止发新卡 + 推理前后双重版本校验）；正常平静用户 0 次 LLM 调用。
- **核心问题**：
  1. **[P0 · 门禁失效] SQL 负面心情列表未随 15 心情改版更新，漏掉 5/7 真实负面心情**（[202612140106_care_freshness.sql](../../supabase/migrations/202612140106_care_freshness.sql) L37 vs [dogcat.tsx](../../src/components/brand/dogcat.tsx) L4–20）：SQL 里还是旧词（`有点累/难过/委屈`），**`疲倦`、`CPU烧了`、`哭泣`、`愤怒`、`做错事` 全部漏判**。
  2. **[P0 · 粒度错配] `todos` 用 `INNER JOIN note_stats` 导致“纯待办高压永不触发，平静笔记+3 条旧待办却每 24h 误触发”**（[202612140106_care_freshness.sql](../../supabase/migrations/202612140106_care_freshness.sql) L40–52）。
  3. **[P0 · 上下文输入] 缺少历史已发关怀卡与当前北京时间**：11:00 AM 窗口容易推荐睡前活动，且因 Prompt 只有一条「倒杯温水」示例又看不到过往卡片及用户是否拒绝，极易反复重复同一句。
  4. **[P1 · 提示词与重试]** Prompt 仍宣称看 `recent_chat` 和「刚完成辛苦的事」，但 SQL 固定传空 `[]` 且只查未完成待办；入参带原始 `id`/`revision`；`audit_private_disclosure` 传入 `private_sources=[]` 使「不大段复述原文」无代码兜底；单用户异常无退避，5 分钟重试一次卡死 `LIMIT 5` 队头。

---

### 5. 跨来源个人记忆提炼 & 共享记忆提取

#### 5A. 跨来源个人记忆提炼（`consolidation.py`）
- **做得好的地方**：票据消费 + `continuation=true` 防 >15 条溢出丢失；两轮 LLM 前均做授权复核；`openjiuwen` 内置 `MemUpdateChecker` 模板本身是中文，无中英错配。
- **核心问题**：
  1. **[P0 · 逻辑断层] `MemUpdateChecker` 的 `DELETE` 冲突淘汰指令被静默丢弃**（[consolidation.py](../../agent-server/app/memory/consolidation.py) L205–213）：习惯/偏好变更后，新旧冲突记忆永久并存。
  2. **[P0 · 成本与脆弱性] 每个老用户双倍 LLM 调用 + `MemUpdateChecker` 双向静默失败**（[consolidation.py](../../agent-server/app/memory/consolidation.py) L178–189）：Call 1 已传 `existing_memories` 却仍调 Call 2；`MemUpdateChecker` 未设 `response_format`，解析报错时 fail-open 放行全部重复，返回非 list/dict 时又 fail-closed 静默丢弃全部有效候选并永久吃掉源票据。
  3. **[P0 · 粒度失控] 勾选待办完成 → 触发整批 15 条记忆失效重提；每日重复待办自满 3 条门槛**（[202610270041_memory_governance.sql](../../supabase/migrations/202610270041_memory_governance.sql) L251）：`completed_at` 变更涨 `revision` 引发级联失效重跑，而 SQL 根本没把 `completed_at` 传给模型。
  4. **[P0 · 上下文输入] 原始 36 位 UUID 与 `revision` 灌入两轮 Prompt 且无 UUID 拦截**（[consolidation.py](../../agent-server/app/memory/consolidation.py) L112–139），每批白费 300–750 Token。
  5. **[P1]** 仅按 `updated_at DESC LIMIT 25` 查已有记忆，超过 25 条后早期偏好会被反复重提；Prompt 还在要求分析永远为空的 `"chat_messages": []`；第 16 条尾部 1 条极短记录也会通过 `continuation=true` 绕过 3 条/60 字门禁白跑一整轮 LLM；`evidence_quote` 盲挂第一条来源。

#### 5B. 共享记忆提取（`process_shared_extraction`）
- **做得好的地方**：已彻底退役旧版共享 LLM 任务，现为 **0 次 LLM 调用**的纯 PostgreSQL 确定性索引，零幻觉、强双人授权、0ms 撤权失效。
- **核心问题**：
  1. **[P0 · Embedding 粒度浪费] 每次状态变更/勾选完成都删旧重建并重调 Embedding API**：`joint_source_before` / `governed_source_before` 在状态切换（`sent → revise → accepted → sender_done → recipient_done`）时每次都涨 `revision` 并把状态拼进向量文本，**单张心意卡/约定走完流程最多触发 5–6 次无意义向量重算**。
  2. **[P0 · 信息缺失] 已达成协商只存 `title`（≤80 字），丢弃 `description` 和 `tasks_json` 具体步骤**，后续助手与建议只能看到模糊标题。
  3. **[P1]** 缺最短长度门禁，`"好"` / `"嗯"` 等 1 字心意卡也会入向量库并占满 `LIMIT 32` 名额；`shared_memory_state` 查询已退役的 `memory_type='pattern'` 永远为空。

---

## 三、专题诊断：向量记忆存储与召回到底有什么作用？

### 1. 现状全景：谁在用、谁没用？

- **全应用唯一真正触发向量召回的用户态功能只有 1 个**：
  - **私人助手 Mango 的按需工具 `recall_my_memories`**（[personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) L196–230），前提还是 ReAct 模型主动决定调用且查询词去空白 `>= 4` 字。
  - 独立路由 `POST /v1/memory/recall` 前端 **0 调用**，仅用于后端单测。
- **其余全部 7 处记忆消费完全没有用向量**（全靠 SQL `ORDER BY updated_at DESC LIMIT N`）：
  - 私人助手基础偏好（固定拼前 5 条 `profile_entries`）；
  - 双周复盘来信（最新 3 条个人记忆）；
  - 关系建议（最新 6 条共同记忆）；
  - 中立调解（最新 3 条共同事实）；
  - 跨来源记忆沉淀去重（最新 25 条字符 bigram + LLM 对比）；
  - Mango 主动关怀（只看 72h 原始笔记和待办，甚至不读长期记忆）；
  - 前端「个人画像 / 共同记忆」页（游标分页展示，无语义搜索）。
- **底层框架真相**：
  - `openjiuwen.core.memory.LongTermMemory`（`self._ltm`）只在启动时初始化注册，**生产读写与召回路径 100% 绕过了它**（避免二次 embed），全部直接调 `PGVectorBaseVectorStore.rank_ledger` 和 `LedgerEmbedding`。
  - `chat_recall_ledger` 在进入 `rank_ledger` **之前**就用 SQL 硬截断了最多 **32 条个人 + 32 条共同 = 64 条**，再按主键精确 JOIN 算余弦距离——因此 PostgreSQL 上的 **HNSW 索引在生产中从未走过，且第 33 条以后的早期记忆永远进不了向量检索**。

### 2. 致命 P0 数学 Bug（生产相关性过滤几乎完全失效）

- [pgvector_adapter.py](../../agent-server/app/memory/pgvector_adapter.py) L352 的 `PGVectorBaseVectorStore.rank_ledger` 调用了 `convert_cosine_distance(d) = (2 - d) / 2 = (1 + cos θ) / 2`，而内存版 `InMemoryBaseVectorStore` 返回原始 `cos θ`。
- 结果：两条**完全无关的正交文本（`cos θ = 0`）**在生产 `pgvector` 里算出 `sim = 0.50`（直接冲过 `sim >= 0.48` 门控），中文不相关句对更是常在 `0.60–0.675`，乘以近期衰减仍远超 `0.25`！
- **直接后果**：只要 Mango 调了 `recall_my_memories`，哪怕账本里毫无相关记忆，也会强行塞满 4 条无关记忆并点亮前端「已参考 4 条记忆」徽章。

### 3. 它真正提供的 3 个核心作用
1. **跨表述语义召回**：用户说「最近总睡不着」，画像存的是「加班高压期容易失眠焦虑」——字面几乎零重合，纯词法直接漏掉，向量相似度才能捞出。
2. **克制按需注入 + 可解释溯源**：避免把几十条记忆全量硬塞进每轮对话，支撑气泡左上角「已参考 N 条记忆」。
3. **0ms 撤权遗忘的强隐私对齐**：删除/归档/撤权触发器立刻清向量 + 事务锁复核版本，确保向量库与主权账本 1:1 严格对齐。

---

## 四、原始整改清单与核对结果

以下保留原方案措辞，具体实现及未完成部分见文首进度表。

### Batch 1 — 生产止血与立竿见影降本（无破坏性，优先做）
- [x] **向量召回量纲修复**：[pgvector_adapter.py](../../agent-server/app/memory/pgvector_adapter.py) `rank_ledger` 统一使用原始余弦 `max(0.0, 1.0 - float(distance))`，并改 [personal_assistant.py](../../agent-server/app/agents/personal_assistant.py) 使时间衰减仅作排序加权不再把 90 天以上老记忆乘死在 `0.25` 门槛下。
- [x] **私人助手 KV 缓存与模型参数修复**：移除随机 `tool_suffix` 污染工具名/Prompt（改为稳定 `ToolCard.name` + 唯一 `ToolCard.id`），恢复 `build_model_configs()` 下发 `temperature=0.4` / `max_tokens=2048` / `timeout` / `thinking=disabled`；设置 `on_max_iterations="final_answer"` 并拦截 `result_type="error"`；为 `draft_actions` 增加 `audit_private_disclosure`。
- [x] **关系建议 SQL 约束修复**：新增迁移为 `private.advice_deliveries.action` CHECK 补充 `'gentle_check_in'`；修复 Reflector `rules[-6:]` 取反、隐私重写 `should_suggest=false` 误报以及 `applied_rule_ids` 合法性交集。
- [x] **Mango 主动关怀 15 心情同步**：新增迁移同步 `private.mango_care_batch` 负面心情名单（补齐 `疲倦 / CPU烧了 / 哭泣 / 愤怒 / 做错事`）并解耦待办 `INNER JOIN note_stats`；注入当前北京时间与近 3 张历史关怀卡。

### Batch 2 — 体验提质与提示词/上下文重构
- [ ] **中立调解补齐核心输入与后台兜底**：把 `negotiations.topic` 与上一版被否决提案摘要传给模型；认领后脱离 `http.disconnect` 避免切页面中止扣配额；`revisionFeedback` 限长并纳入 `raw_private_texts`；单次超时收敛至 `<=35s` 且 `audit_private_disclosure` 单趟收集多处泄漏片段；中文化 `communication_signals` 并封堵 `视角 1/2` 归因泄露。
- [x] **双周复盘来信去重与时间序修复**：拆分周六 `memo`（生活来信）与周日 `emotion`（情绪来信）Prompt 侧重，不再覆写为 `"combined"`；剥离 `space`/记忆 `id` 原始 UUID；主/辅域统一按最新优先裁剪或均匀采样并动态分配空桶预算；`cross_domain_connections` 纳入隐私审计并将合并上限放宽至 DB 容许范围；对齐署名与 CST 日期。
- [ ] **私人助手上下文打磨**：按天注入北京时间、工具时间转 CST；区分 `"Mango 猫狗"` 陪伴空间与双人空间 Prompt；`read_my_memos` 优先未完成项、无非偏好记忆时不暴露 `recall_my_memories`；`TicketStore` 加单用户配额上限。

### Batch 3 — 记忆演进闭环与向量资产放大（路线 A）
- [ ] **跨来源沉淀与共享提取减噪**：接通 `MemUpdateChecker` `DELETE` 冲突替换（或合并为单次 LLM + pgvector 语义查重省 50% 调用）；待办 `completed_at` 切换与共享约定勾选不再触发无意义 `revision` 失效与重算 Embedding；协商共同事实补全 `description` / 步骤摘要；剔除 1–5 字超短心意卡噪声并清掉 Prompt 里的空 `chat_messages`。
- [x] **关系建议 Playbook 按接收方隔离**：将 `ace_advice_playbooks` 改为按 `(relationship_id, recipient_user_id, rule_id)` 隔离，履约前端隐私承诺，并将同步反馈蒸馏改为去重/防刷或异步化。
- [ ] **向量记忆复用赋能 4 大引擎**：将已有向量复用到中立调解（按议题召回共同事实）、关系建议（按情绪召回共同记忆）、Mango 关怀（召回个人安抚偏好）、记忆沉淀（全库向量去重），并在记忆数 >32 条时启用 `scope_id` 语义粗召回 + 实时授权复核。
