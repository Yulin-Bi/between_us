# 知间（Between Us）— openJiuwen 生态资产与社区 PR 贡献包

> **参赛队伍**：创意才是未来队 ｜ **作品**：知间（Between Us）
> **线上体验**：https://zhijianapp.online ｜ **发布账号**：`@JacsonPile`（[openJiuwen Agentic Hub](https://agentichub.openjiuwen.com/)）
> **成果总览**：**11 个**跨行业标准化资产（覆盖全部 6 大 Hub 资产类型：6 个原生插件、1 个专家模板、1 个技能、1 个专家团、1 个连接器、1 个 SwarmSkill；**全部 11 项均已在 openJiuwen Agentic Hub 公开**） + **4 个**上游社区 PR（覆盖 `agent-memory`、`agent-core` 与 `jiuwenswarm` 三个仓库，其中 `jiuwenswarm#11940` 已合入 `develop`）。

---

## 一、11 个 Agentic Hub 标准化生态资产（6 大类型全覆盖）

| 资产类型 | Agentic Hub 发布名称（标识） | 通用复用场景 | 源码目录 | 状态 |
| --- | --- | --- | --- | :---: |
| **原生插件 (`plugin`)** | 双域隐私治理与遗忘记忆插件 (`privacy-scoped-memory-plugin`) | 多主体协作 Agent（亲密关系/家庭/医患/师生/HR/律所）的双域记忆隔离、用途授权、双时态 `superseded` 过滤、4 档离散重要性衰减、跨轨原子遗忘与 S3 强凭证/全偏移零原文泄漏防火墙 | [plugins/privacy-scoped-memory-plugin](plugins/privacy-scoped-memory-plugin/README.md) | ✅ Hub 已公开 |
| **专家模板 (`agent_template`)** | 隐私守护型客观第三方调解专家 (`neutral-privacy-mediator`) | 伴侣协商、室友公约、跨团队排期分歧调解（确定性 4 段 `Workflow` + 公开确认/授权原稿与未共享私密分层审计重写） | [experts/neutral-privacy-mediator](experts/neutral-privacy-mediator/README.md) | ✅ Hub 已公开 |
| **技能 (`skill`)** | 跨维度纵向复盘与低压力行动建议 (`longitudinal-life-recap`) | 个人成长/健康/研发日志的跨维度纵向复盘（零额外 LLM 的 L0/L1/L2 分层摘要、`TiktokenCounter` 优雅降级装填与源版本指纹缓存） | [skills/longitudinal-life-recap](skills/longitudinal-life-recap/README.md) | ✅ Hub 已公开 |
| **专家团 (`agent_group`)** | 多主体隐私协作与自进化关怀专家团 (`privacy-care-collaboration-team`) | 三角色协作编排（总控官 `leader` + 确认门控陪伴倾听员 + 贝叶斯效用 ACE 策略关怀师），实现域隔离路由、未确认草案自动作废与新鲜度策略排序 | [expert-groups/privacy-care-collaboration-team](expert-groups/privacy-care-collaboration-team/README.md) | ✅ Hub 已公开 |
| **连接器 (`mcp`)** | PostgreSQL ACE 自进化策略库连接器 (`postgres-ace-playbook-connector`) | 面向 `ContextEvolver` (`ACEMemory`) 的 PostgreSQL/SQLite 标准 stdio-mcp 连接器，内置贝叶斯先验平滑效用（`k=2.0`）、30 天新鲜度衰减、7 天防抖与探索名额保护 | [connectors/postgres-ace-playbook-connector](connectors/postgres-ace-playbook-connector/README.md) | ✅ Hub 已公开 |
| **蜂群技能 (`SwarmSkill`)** | 低打扰主动关怀与防疲惫门禁蜂群技能 (`proactive-low-pressure-care-swarm`) | 信号观察员 + 防疲惫门禁治理员 + 低压关怀撰写员三角色协同，强制执行多条跨日、时间窗、冷却期与暂停门禁及反说教审计 | [swarm-skills/proactive-low-pressure-care-swarm](swarm-skills/proactive-low-pressure-care-swarm/README.md) | ✅ Hub 已公开 |
| **原生插件 (`plugin`)** | 多租户会话级 BYOK 临时密钥托管插件 (`ephemeral-byok-key-vault`) | 用户自带 API Key 的内存 AES-256-GCM 分片票据、会话 AAD 绑定、出站白名单与 S3 强凭证/150ms 防 ReDoS 清洗 Rail 及结构化日志脱敏 | [plugins/ephemeral-byok-key-vault](plugins/ephemeral-byok-key-vault/README.md) | ✅ Hub 已公开 |
| **原生插件 (`plugin`)** | 人工确认写操作与防误改插件 (`confirmable-action-draft-plugin`) | 让 AI 改数据前先查原记录、用临时编号代替真实 ID、生成待确认卡片，用户点头才生效，防乱改和切号误提交 | [plugins/confirmable-action-draft-plugin](plugins/confirmable-action-draft-plugin/README.md) | ✅ Hub 已公开 |
| **原生插件 (`plugin`)** | 双通道公平排队与安全流式输出插件 (`adaptive-stream-fair-queue-plugin`) | 平台用户与自带 Key 用户双通道公平排队防饿死，流式吐字暂留边界敏感词，命中风控立刻发撤回并切整段缓冲 | [plugins/adaptive-stream-fair-queue-plugin](plugins/adaptive-stream-fair-queue-plugin/README.md) | ✅ Hub 已公开 |
| **原生插件 (`plugin`)** | 可追溯混合检索与记忆提炼插件 (`verifiable-hybrid-recall-plugin`) | 中文 UTC+8 时间窗解析与属性门控、零内存 BM25 + 语义 + 别名保护精排与同域去重；记忆提炼逐字核验、拦截他人习惯并以 4 类保守冲突链交由用户确认 | [plugins/verifiable-hybrid-recall-plugin](plugins/verifiable-hybrid-recall-plugin/README.md) | ✅ Hub 已公开 |
| **原生插件 (`plugin`)** | 零原文出站决策与本地建议插件 (`closed-enum-zero-leak-advisor`) | 调外部大模型提建议时只发本地提炼的状态标签、绝不传私人原文，最终文案本地拼装并防原文碰撞静默拦截 | [plugins/closed-enum-zero-leak-advisor](plugins/closed-enum-zero-leak-advisor/README.md) | ✅ Hub 已公开 |

### 一键校验并生成 Hub 上传包（`.zip`）

```bash
python openjiuwen-assets/scripts/validate_and_package.py --build-zips
```

执行后会在 `.tmp-build/hub-zips/` 生成可直接上传至 openJiuwen Agentic Hub 的 11 个确定性归档包。

---

## 二、4 个上游社区 PR 贡献包（均为真实生产与打包校验中发现并落地的硬核问题，全部 CI 全绿）

| 目标仓库 | 类型 | 标题与链接 | 目录 |
| --- | --- | --- | --- |
| `openJiuwen/agent-memory` | Feature PR + Issue | `feat(memory): enhance PgVectorStore with extension_schema, native upsert, and ivfflat`<br>Issue: https://gitcode.com/openJiuwen/agent-memory/issues/532 ｜ PR: https://gitcode.com/openJiuwen/agent-memory/pull/742 | [pr1-agent-core-pgvector-base-store](upstream-prs/pr1-agent-core-pgvector-base-store/PR_DESCRIPTION.md) |
| `openJiuwen/jiuwenswarm` | Bugfix PR（✅ 已合入 `develop`）+ Issue | `fix(marketplace): avoid flagging LLM max_tokens config keys as sensitive credentials`<br>PR: https://gitcode.com/openJiuwen/jiuwenswarm/pull/11940（**已合并入 `develop`**） + `#5951` Windows Git LFS/LongPath 复现补充 | [pr2-jiuwenswarm-publish-adapter-and-windows-clone](upstream-prs/pr2-jiuwenswarm-publish-adapter-and-windows-clone/PR_DESCRIPTION.md) |
| `openJiuwen/agent-core` | Bugfix PR + Issue | `fix(retrieval): prevent OpenAIEmbedding retry amplification and cancel failed embed_documents batches`<br>Issue: https://gitcode.com/openJiuwen/agent-core/issues/2864 ｜ PR: https://gitcode.com/openJiuwen/agent-core/pull/4629（`ci-successful`） | [pr3-agent-core-embedding-retries-and-batch-safety](upstream-prs/pr3-agent-core-embedding-retries-and-batch-safety/PR_DESCRIPTION.md) |
| `openJiuwen/jiuwenswarm` | Bugfix PR + Issue | `fix(marketplace): reject missing or archive-excluded MCP token credentials.file during publish`<br>Issue: https://gitcode.com/openJiuwen/jiuwenswarm/issues/8663 ｜ PR: https://gitcode.com/openJiuwen/jiuwenswarm/pull/12888（`ci-successful` · `AI-Reviewed` R2 PASS） | [pr4-jiuwenswarm-mcp-excluded-credentials-file](upstream-prs/pr4-jiuwenswarm-mcp-excluded-credentials-file/PR_DESCRIPTION.md) |

---

## 三、运行全部 11 项独立生态资产离线单元测试

```bash
pytest openjiuwen-assets --ignore=openjiuwen-assets/upstream-prs -v
```
