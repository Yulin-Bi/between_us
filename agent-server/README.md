# 知间 openJiuwen Agent Server

基于 Python 3.12、FastAPI 与 [openJiuwen](https://github.com/openJiuwen-ai/agent-core) 构建，版本以 [pyproject.toml](pyproject.toml) 和 [uv.lock](uv.lock) 为准。正式接口使用 `https://api.zhijianapp.online`，通过香港 Caddy 反向代理。Agent 在 Docker 网络内访问自建 Supabase 的 Kong 和 PostgreSQL。

## 核心模块

- **对话和向量模型**。[模型适配](app/llm.py)读取[配置](app/config.py)。代码默认向量模型为 `BAAI/bge-m3`，2026-12-20 核对的香港环境使用 `LLM_MODEL=deepseek-flash`、`EMBEDDING_MODEL=text-embedding-v3`、`EMBEDDING_DIM=1024` 和 `MEMORY_VECTOR_BACKEND=pgvector`。切换模型前核对向量维度和既有索引。
- **预算与用量**。平台与个人密钥聊天共用 `LLM_MAX_TOKENS`，默认单次最多 4,096。已有部署请核对环境变量的显式覆盖。结构化任务各有上限，见[模型预算与用量](../docs/architecture/README.md#模型预算与用量)。管理页的「基础设施」按业务展示进程启动以来的请求、缓存、截断与缺报。向量用量另计。
- **双域隐私记忆与混合检索**。[记忆服务](app/memory/dual_domain.py)使用 openJiuwen 和 pgvector，严格隔离 `personal:{user_id}` 与 `shared:{relationship_id}`。同一作用域内的相同正文可以合并计算。版本、授权、撤权清理和最终写回仍按每条记录独立处理。
- **输出检查**。[隐私护栏](app/rails/privacy_firewall.py)检查内部标识和原文重合。私人助手暂存可能构成标识的流式前缀，校验回答与草案，错误或缺失的终帧不得提交。复盘同时检查关联字段与最终拼装文本。
- **关系建议**。[建议引擎](app/agents/advice_engine.py)在本地识别否定、拒绝、恢复和连续信号。模型仅接收需求类别、是否重复、允许的动作和简短偏好。接收人看到的文字由本地模板生成。正式环境从已认领任务读取该接收人的规则，不读取本地策略文件。
- **反馈**。自 165 起，网页只调用 `submit_advice_feedback`，同一事务保存反馈、更新暂停和接收人的固定策略。改票只算最后一票，已生效的暂停保留。旧客户端同步接口仍复核数据库真值和租约，不占用前台模型队列。
- **关怀与回顾**。[关怀](app/agents/mango_care.py)过滤已恢复的信号、近期拒绝的同类邀请和催促语气。[复盘](app/agents/recap_engine.py)区分记录更新、创建、截止和实际完成时间，只使用同主题历史做对比。输入和输出限制见[上下文说明](../docs/architecture/README.md#协商复盘与主动关怀的上下文)。
- **跨来源比对**。[记忆提炼](app/memory/consolidation.py)一次生成候选、证据和比对结果。只把可核对的摘录关联到真实来源。异常或缺项时保留来源票据，交给后台退避重试。新旧偏好冲突时由用户确认是否替换。
- **协商召回**。[协商检索](app/memory/negotiation.py)只用已授权的公开议题查询同空间共享向量。模型输入由数据库按租约、授权、版本及正文摘要复核。近期事实和较早的相关记录分开提供。验收时分别检查提案标题、摘要、理由及执行步骤，并检查已完成、无关和过时的信息是否被误作待办。工作流日志过滤输入、生成正文和供应商异常原文，保留错误类别与定位信息。
- **进度与向量**。升级至迁移 168 并核对 PostgREST 权限。共享约定仅改变进度时，已按标题编码的向量可以在同一来源和同一授权内复用。切换嵌入模型或维度后须重新同步。旧记录在首次变更时按需转换，无需批量重建。
- **私人整理**。[整理入口](app/agents/brief_alignment.py)默认参考本人授权画像与近 7 天生活和情绪。原始记录只在服务端生成通用提示，整理问答不单独落库。按 `alignment` 和 `mediation` 分开统计。核对迁移 167 和 168、本人双稿历史及对方单稿可见性。
- **私人陪伴助手**（[app/agents/personal_assistant.py](app/agents/personal_assistant.py)）通过 `ReActAgent` 和 `ContextEngine` 接收[按 Token 估算的历史窗口与早期摘录](app/agents/chat_context.py)。长期记忆仍由 `recall_my_memories` 按需召回，只有实际召回时才展示「已参考记忆」徽章。构建镜像时缓存 `cl100k_base` 词表，服务启用模型时预加载。 [本轮查询范围](app/agents/chat_reads.py)同时约束工具注册和执行。「只查备忘」和「只查待办」分别按种类查询。「仅根据本条消息」不附带历史、偏好或工具。
- **搜索与翻页**。迁移 162、163 一起应用。[筛选识别](app/agents/chat_filters.py)和[参数检查](app/agents/chat_search.py)支持关键词、北京时间范围、情绪、类型及状态。总条数和去重天数由数据库计算。续页只延续同会话最近一轮仍有效的列表，来源变化后需要重查。[查询口径](../docs/architecture/README.md#记录搜索与统计)列出时间字段和限制。
- **工具决策与来源**。平台和个人密钥共用[查询范围](app/agents/chat_reads.py)与[请求适配器](app/agents/chat_transport.py)。模型可自主决定是否查询获准的资料。明确要求核对多类资料时，先逐项读取再恢复自主选择。单轮至多执行四次有效工具操作，重复请求或到达上限后留出回答机会。
- [来源摘要](app/agents/chat_sources.py)按实际执行顺序生成，包含筛选口径、条数和页码。迁移 164 在保存时校验记忆命中，用私有依赖表记录关联。新消息与 SSE 的 `recalledMemories` 为空数组，保留旧消息兼容读取。
- **长期记忆召回**。先部署[迁移 151](../supabase/migrations/202612200151_extend_chat_recall.sql)。个人或共享记忆的首批 32 条已满时，pgvector 才会在对应范围补找较早的记录。同一查询复用一次向量，短词可按字面检索。向量只提供候选线索，正文必须由数据库重新授权，聊天提交仍检查快照。切换嵌入模型前，应用该模型的样本复测[相关性阈值](app/memory/relevance.py)。
- **关联检索**。先应用[迁移 173](../supabase/migrations/202612230173_related_items.sql)，再切换 Agent。建 GIN 索引会阻塞备忘写入，锁等待上限为 4 秒，需在数据副本上演练建索引时间和占用空间。聊天可用 `read_my_memos(topic=...)` 在本人随记和待办中找关联项，日期、状态、分页或统计走原查询，精确条件 `q` 优先。聊天回忆工具可在主查询后用 `|` 附加最多四个别称，只有主查询参与向量化。工具选择由模型决定。
- **协商与隐私**。[调解工作流](app/agents/neutral_mediator.py)处理已授权的内容。共享同意绑定内容版本，双方达成共识后只读。心意卡约定保留双方确认流程。
- **后台调度**。[调度器](app/workers/background.py)按配置检查个人记忆提炼、共享提取、向量同步、周期回顾、建议、Mango 关怀和账号注销。共享提取的读取凭据随队列项保存，关系建议的输入快照随任务保存。详见[数据结构与迁移](../docs/architecture/README.md#数据库结构与迁移)。
- **免打扰**。迁移 159 复核近 72 小时的全部已授权情绪笔记，模型只接收分类、时间及数量。关系建议另按本批授权记录检查拒绝。两者都依赖中文规则，生效范围不同。

### 私聊长期记忆

先依次部署[迁移 174](../supabase/migrations/202612230174_chat_memory_access.sql)、[迁移 175](../supabase/migrations/202612230175_chat_memory_turn.sql)和[迁移 176](../supabase/migrations/202612230176_chat_memory_links.sql)，再更新服务和网页。用户默认未授权，开启后由 Agent 自主选择 `remember`、`update_memory` 和 `forget_memory`。只在本人同一空间使用。禁止保存、拒查、仅使用本轮输入或代拟消息时收窄可用操作。未授权时，当前线程的可见原话仍能用于回答。

同一会话优先用用户原话，单次任务的参数、尚未决定的想法和同义重述原则上不用另存。判断保存价值时，模型考虑当前任务结束后这条信息能否帮助今后的选择。模型可选择保留本轮完整陈述或连续原文片段。若一段包含多项事实，由模型判断是否局部更正。局部更正另记变化，未改的事实保留。检索时可沿同一空间内两个独立的共同词补充至多两条候选，候选只供核实，不用于代拟或编辑。服务端校验原话是否完整，校验失败就不提交该提案。话题有交集时，只提示可能有线索，原文仍需主动查询。确需跨会话使用的限时例外保留适用范围，读取时用原记录日期判断是否到期。这里只调整新增提案和读取，不批量移除旧记忆。更正省略对象名时，模型可以从原记录摘取主体。服务端仅用它生成限定账号和空间的查询指纹。遗忘时，相邻原话只帮助定位，改动仍需要目标自己的引用。参见[更正与遗忘测试](tests/test_chat_links.py)、[期限测试](tests/test_chat_validity.py)、[保存与更正测试](tests/test_chat_retention.py)、[查询范围测试](tests/test_private_recall_scope.py)。

工具不会单独写库。[聊天提交](app/main.py)会把私有指令交给 `finish_chat_request`。响应必须在事务成功后发送。旧数据库无法执行这些指令，应用端只在收到有效的授权版本后注册写工具。详见[记忆范围与撤回](../docs/architecture/README.md#私聊怎样跨会话保留事实)和[回归测试](tests/test_chat_memory_actions.py)。

当用户说到一项变化，模型可区分发生时间和有效期。临时安排与常态分开保存。条件结束时，模型可更新只描述这项例外的原话，或补记进展。局部更正不会改写旧记录。完整替换和遗忘均需本轮查到的有效引用。详见[生命周期测试](tests/test_chat_lifecycle.py)。

[事实复核](app/agents/chat_fact_review.py)在同一轮对话内完成。多条记忆可能混淆、连续问答需要核对或为用户斟酌措辞时，助手可在交付前比对原话与候选稿。复核最多增加一次只生成文本的请求，沿用同一模型和密钥，仍受每轮五次请求上限约束。长上下文、已提交变更提案等情况跳过复核。[复核测试](tests/test_chat_fact_review.py)覆盖流式隔离、异常和用量。

## 接口与运行状态

[路由定义](app/main.py)是接口路径和请求类型的依据。

| 入口 | 用途 |
| --- | --- |
| `GET /health`、`GET /ready` | 前者检查进程和配置，后者探测依赖。生产容器使用 [就绪检查](app/readiness.py)。 |
| `POST /v1/personal-agent` | 私人助手 SSE。验证断流和重试时，同时核对请求 ID、最终消息和管理员概览中 `modelUsage.platform.requests` 的增量。 |
| `/v1/negotiation`、`/v1/relationships`、`/v1/wish-cards` | 协商、空间与心意卡的业务入口。 |
| `/v1/memory/recall`、`/v1/memory/sync`、`/v1/advice/*` | 记忆召回、向量同步、建议反馈和规则读取。 |
| `POST /v1/internal/workers/run` | 内部调度，使用 `X-Worker-Secret`。 |
| `GET /admin`、`/v1/admin/*` | 看板页面与管理接口。管理接口通过 `X-Admin-Secret` 鉴权，手动运行入口为 `POST /v1/admin/workers/run`。 |

后台任务先用 `dryRun` 预览，再核对实际执行范围。业务写入若返回 `UPSTREAM_WRITE_UNCERTAIN`，先读取最终状态，避免重复提交。

## 本地开发与测试

1. 复制环境变量模板并填写本地/测试凭据（切勿提交 `.env`）：

```powershell
Copy-Item agent-server\.env.example agent-server\.env
```

2. 使用 Python 3.12 虚拟环境启动（Windows 下建议将 venv 放在 `%LOCALAPPDATA%\zhijian-agent-venv`，避开 OneDrive 同步锁）：

```powershell
& "$env:LOCALAPPDATA\zhijian-agent-venv\Scripts\uvicorn.exe" app.main:app --app-dir agent-server --host 127.0.0.1 --port 8000 --reload
```

3. 运行单元测试：

```powershell
& "$env:LOCALAPPDATA\zhijian-agent-venv\Scripts\pytest.exe" agent-server/tests -v
```

## 生产 Docker 部署

生产使用 [docker-compose.prod.yml](docker-compose.prod.yml) 和 [Caddyfile](Caddyfile)。在隔离环境验证镜像与数据库迁移后，按[运维手册](../docs/operations/DEPLOYMENT_AND_OPS.md#发布顺序与兼容性)执行[镜像切换](scripts/deploy-verified.sh)，复核实际运行镜像和 `/ready`。应用镜像回退与数据库恢复分别处理。开发用 Compose 保持独立配置和端口。
