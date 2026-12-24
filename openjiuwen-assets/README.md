# 知间（Between Us）— openJiuwen 生态资产与社区 PR 贡献包

> **参赛队伍**：创意才是未来队 ｜ **作品**：知间（Between Us）
> **线上体验**：https://zhijianapp.online ｜ **发布账号**：`@JacsonPile`（[openJiuwen Agentic Hub](https://agentichub.openjiuwen.com/)）
> **成果总览**：**7 个**跨行业标准化资产（覆盖全部 6 大 Hub 资产类型：插件、专家、技能、专家团、连接器、SwarmSkill；**全部 7 项均已在 openJiuwen Agentic Hub 过审公开 `v1.0.0`**） + **4 个**高质量上游社区 PR（`agent-core` 与 `jiuwenswarm` 各 2 个，全部 `ci-successful` 绿灯，其中 `jiuwenswarm#11940` 已合入 `develop`）。

---

## 一、7 个 Agentic Hub 标准化生态资产（6 大类型全覆盖）

| 资产类型 | Agentic Hub 发布名称（标识） | 通用复用场景 | 源码目录 | 状态 |
| --- | --- | --- | --- | :---: |
| **原生插件 (`plugin`)** | 双域隐私治理与遗忘记忆插件 (`privacy-scoped-memory-plugin`, `v1.1.0`) | 多主体协作 Agent（亲密关系/家庭/医患/师生/HR/律所）的双域记忆隔离、用途授权、时间衰减与全偏移零原文泄漏防火墙 | [plugins/privacy-scoped-memory-plugin](plugins/privacy-scoped-memory-plugin/README.md) | ✅ v1.1.0 已构建待更新发布（v1.0.0 已公开） |
| **专家模板 (`agent_template`)** | 隐私守护型客观第三方调解专家 (`neutral-privacy-mediator`, `v1.1.0`) | 伴侣协商、室友公约、跨团队排期分歧调解（确定性 4 段 `Workflow` + 公开确认/授权原稿与未共享私密分层审计重写） | [experts/neutral-privacy-mediator](experts/neutral-privacy-mediator/README.md) | ✅ v1.1.0 已构建待更新发布（v1.0.0 已公开） |
| **技能 (`skill`)** | 跨维度纵向复盘与低压力行动建议 (`longitudinal-life-recap`, `v1.0.0`) | 个人成长/健康/研发日志的跨维度纵向复盘（`TiktokenCounter` 分层预算 + 反馈策略规则注入） | [skills/longitudinal-life-recap](skills/longitudinal-life-recap/README.md) | ✅ Hub 发布成功 · 公开 |
| **专家团 (`agent_group`)** | 多主体隐私协作与自进化关怀专家团 (`privacy-care-collaboration-team`, `v1.0.0`) | 三角色协作编排（总控官 `leader` + 确认门控陪伴倾听员 + ACE 策略关怀师），实现域隔离路由与未确认草案自动作废 | [expert-groups/privacy-care-collaboration-team](expert-groups/privacy-care-collaboration-team/README.md) | ✅ Hub 发布成功 · 公开 |
| **连接器 (`mcp`)** | PostgreSQL ACE 自进化策略库连接器 (`postgres-ace-playbook-connector`, `v1.0.0`) | 弥补 `ContextEvolver` 缺少关系型持久化连接器的空白，提供 PostgreSQL/SQLite 标准 stdio-mcp 策略排序、反馈演进与降权淘汰工具 | [connectors/postgres-ace-playbook-connector](connectors/postgres-ace-playbook-connector/README.md) | ✅ Hub 发布成功 · 公开 |
| **蜂群技能 (`SwarmSkill`)** | 低打扰主动关怀与防疲惫门禁蜂群技能 (`proactive-low-pressure-care-swarm`, `v1.0.0`) | 信号观察员 + 防疲惫门禁治理员 + 低压关怀撰写员三角色协同，强制执行多条跨日、时间窗、冷却期与暂停门禁及反说教审计 | [swarm-skills/proactive-low-pressure-care-swarm](swarm-skills/proactive-low-pressure-care-swarm/README.md) | ✅ Hub 发布成功 · 公开 |
| **原生插件 (`plugin`)** | 多租户会话级 BYOK 临时密钥托管插件 (`ephemeral-byok-key-vault`, `v1.0.0`) | 用户自带 API Key 的内存 AES-256-GCM 分片票据、会话 AAD 绑定、出站白名单与 `CredentialRedactionRail` 防泄漏清洗 | [plugins/ephemeral-byok-key-vault](plugins/ephemeral-byok-key-vault/README.md) | ✅ Hub 发布成功 · 公开 |

### 一键校验并生成 Hub 上传包（`.zip`）

```bash
python openjiuwen-assets/scripts/validate_and_package.py --build-zips
```

执行后会在 `.tmp-build/hub-zips/` 生成可直接上传至 openJiuwen Agentic Hub 的 7 个确定性 zip 包（均已过审公开 `v1.0.0`）：
- `privacy-scoped-memory-plugin-1.1.0.zip`（原生插件 · v1.1.0 升级包）
- `neutral-privacy-mediator-1.1.0.zip`（专家模板 · v1.1.0 升级包）
- `longitudinal-life-recap-1.0.0.zip`（技能 · 已过审公开）
- `privacy-care-collaboration-team-1.0.0.zip`（专家团 · 已过审公开）
- `postgres-ace-playbook-connector-1.0.0.zip`（MCP 连接器 · 已过审公开）
- `proactive-low-pressure-care-swarm-1.0.0.zip`（SwarmSkill · 已过审公开；Hub 网页端支持直接上传干净的 `openjiuwen-assets/swarm-skills/proactive-low-pressure-care-swarm/` 文件夹）
- `ephemeral-byok-key-vault-1.0.0.zip`（BYOK 安全插件 · 已过审公开）

---

## 二、4 个上游社区 PR 贡献包（均为真实生产与打包校验中发现并落地的硬核问题，全部 CI 全绿）

| 目标仓库 | 类型 | 标题与链接 | 目录 |
| --- | --- | --- | --- |
| `openJiuwen/agent-core` | Feature PR + Issue | `feat(store): add PGVectorStore implementing BaseVectorStore for LongTermMemory`<br>Issue: https://gitcode.com/openJiuwen/agent-core/issues/2606 ｜ PR: https://gitcode.com/openJiuwen/agent-core/pull/4259（`ci-successful`） | [pr1-agent-core-pgvector-base-store](upstream-prs/pr1-agent-core-pgvector-base-store/PR_DESCRIPTION.md) |
| `openJiuwen/jiuwenswarm` | Bugfix PR（✅ 已合入 `develop`）+ Issue | `fix(marketplace): avoid flagging LLM max_tokens config keys as sensitive credentials`<br>PR: https://gitcode.com/openJiuwen/jiuwenswarm/pull/11940（**已合并入 `develop`**） + `#5951` Windows Git LFS/LongPath 复现补充 | [pr2-jiuwenswarm-publish-adapter-and-windows-clone](upstream-prs/pr2-jiuwenswarm-publish-adapter-and-windows-clone/PR_DESCRIPTION.md) |
| `openJiuwen/agent-core` | Bugfix PR + Issue | `fix(retrieval): prevent OpenAIEmbedding retry amplification and cancel failed embed_documents batches`<br>Issue: https://gitcode.com/openJiuwen/agent-core/issues/2864 ｜ PR: https://gitcode.com/openJiuwen/agent-core/pull/4629（`ci-successful` · 11/11 全绿） | [pr3-agent-core-embedding-retries-and-batch-safety](upstream-prs/pr3-agent-core-embedding-retries-and-batch-safety/PR_DESCRIPTION.md) |
| `openJiuwen/jiuwenswarm` | Bugfix PR + Issue | `fix(marketplace): reject missing or archive-excluded MCP token credentials.file during publish`<br>Issue: https://gitcode.com/openJiuwen/jiuwenswarm/issues/8663 ｜ PR: https://gitcode.com/openJiuwen/jiuwenswarm/pull/12888（`ci-successful` · `AI-Reviewed` R2 PASS） | [pr4-jiuwenswarm-mcp-excluded-credentials-file](upstream-prs/pr4-jiuwenswarm-mcp-excluded-credentials-file/PR_DESCRIPTION.md) |

---

## 三、运行全部生态资产与 PR 单测

```bash
pytest openjiuwen-assets -v
```
