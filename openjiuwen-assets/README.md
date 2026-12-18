# 知间（Between Us）— openJiuwen 生态资产与社区 PR 贡献包

> **参赛队伍**：创意才是未来队 ｜ **作品**：知间（Between Us）
> **线上体验**：https://zhijianapp.online ｜ **发布账号**：`@JacsonPile`（[openJiuwen Agentic Hub](https://agentichub.openjiuwen.com/)）
> **成果总览**：3 个跨行业标准化资产已全部在 openJiuwen Agentic Hub **过审并公开发布（`v1.0.0`）** + 2 个高质量上游社区 PR（`agent-core` 与 `jiuwenswarm`）全部 CI 绿灯通过。

---

## 一、3 个 Agentic Hub 已过审公开资产

| 资产类型 | Agentic Hub 发布名称（标识） | 通用复用场景 | 源码目录 | 状态 |
| --- | --- | --- | --- | :---: |
| **原生插件 (`plugin`)** | 双域隐私治理与遗忘记忆插件 (`privacy-scoped-memory-plugin`, `v1.0.0`) | 多主体协作 Agent（亲密关系/家庭/医患/师生/HR/律所）的双域隐私隔离、用途授权、时间衰减与零原文泄漏防火墙 | [plugins/privacy-scoped-memory-plugin](plugins/privacy-scoped-memory-plugin/README.md) | ✅ Hub 发布成功 · 公开 |
| **专家模板 (`agent_template`)** | 隐私守护型客观第三方调解专家 (`neutral-privacy-mediator`, `v1.0.0`) | 伴侣协商、室友公约、跨团队排期分歧调解（确定性 4 段 `Workflow` + 自动脱敏重写） | [experts/neutral-privacy-mediator](experts/neutral-privacy-mediator/README.md) | ✅ Hub 发布成功 · 公开 |
| **技能 (`skill`)** | 跨维度纵向复盘与低压力行动建议 (`longitudinal-life-recap`, `v1.0.0`) | 个人成长/健康/研发日志的跨维度纵向复盘（`TiktokenCounter` 分层预算 + 反馈策略规则注入） | [skills/longitudinal-life-recap](skills/longitudinal-life-recap/README.md) | ✅ Hub 发布成功 · 公开 |

### 一键校验并生成 Hub 上传包（`.zip`）

```bash
python openjiuwen-assets/scripts/validate_and_package.py --build-zips
```

执行后会在 `.tmp-build/hub-zips/` 生成可直接上传至 openJiuwen Agentic Hub 的 3 个确定性 zip 包：
- `privacy-scoped-memory-plugin-1.0.0.zip`
- `neutral-privacy-mediator-1.0.0.zip`
- `longitudinal-life-recap-1.0.0.zip`

---

## 二、2 个上游社区 PR 贡献包（均为真实研发与校验中发现并落地的硬核问题）

| 目标仓库 | 类型 | 标题与链接 | 目录 |
| --- | --- | --- | --- |
| `openJiuwen/agent-core` | Feature PR + Issue | `feat(store): add PGVectorStore implementing BaseVectorStore for LongTermMemory`<br>Issue: https://gitcode.com/openJiuwen/agent-core/issues/2606 ｜ PR: https://gitcode.com/openJiuwen/agent-core/pull/4259 | [pr1-agent-core-pgvector-base-store](upstream-prs/pr1-agent-core-pgvector-base-store/PR_DESCRIPTION.md) |
| `openJiuwen/jiuwenswarm` | Bugfix PR + Issue | `fix(marketplace): avoid flagging LLM max_tokens config keys as sensitive credentials`<br>PR: https://gitcode.com/openJiuwen/jiuwenswarm/pull/11940 + `#5951` Windows Git LFS/LongPath 复现补充 | [pr2-jiuwenswarm-publish-adapter-and-windows-clone](upstream-prs/pr2-jiuwenswarm-publish-adapter-and-windows-clone/PR_DESCRIPTION.md) |

---

## 三、运行全部生态资产与 PR 单测

```bash
pytest openjiuwen-assets -v
```
