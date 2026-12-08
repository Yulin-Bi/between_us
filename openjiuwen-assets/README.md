# 知间（Between Us）— openJiuwen 生态资产与社区 PR 贡献包

> **参赛队伍**：创意才是未来队 ｜ **作品**：知间（Between Us）
> **目标**：向 [openJiuwen Agentic Hub](https://agentichub.openjiuwen.com/) 沉淀 3 个高通用性标准化资产 + 向 `openJiuwen-ai/agent-core` 与 `openJiuwen-ai/jiuwenswarm` 提交 2 个真实高质量社区 PR（含完整单元测试与补丁）。

---

## 一、3 个 Agentic Hub 标准化可复用资产

| 资产类型 | 资产标识 | 通用复用场景 | 源码目录 | 官方打包校验 |
| --- | --- | --- | --- | :---: |
| **原生插件 (`plugin`)** | `privacy-scoped-memory-plugin` (`1.0.0`) | 多主体协作 Agent（亲密关系/家庭/医患/师生/HR/律所）的双域隐私隔离、用途授权、时间衰减与零原文泄漏防火墙 | [plugins/privacy-scoped-memory-plugin](plugins/privacy-scoped-memory-plugin/README.md) | ✅ `jiuwenswarm.asset_package_builder` 通过 |
| **专家模板 (`agent_template`)** | `neutral-privacy-mediator` (`1.0.0`) | 伴侣协商、室友公约、跨团队排期分歧调解（确定性 4 段 `Workflow` + 自动脱敏重写） | [experts/neutral-privacy-mediator](experts/neutral-privacy-mediator/README.md) | ✅ `jiuwenswarm.asset_package_builder` 通过 |
| **技能 (`skill`)** | `longitudinal-life-recap` (`1.0.0`) | 个人成长/健康/研发日志的跨维度纵向复盘（`TiktokenCounter` 分层预算 + 反馈策略规则注入） | [skills/longitudinal-life-recap](skills/longitudinal-life-recap/README.md) | ✅ `jiuwenswarm.asset_package_builder` 通过 |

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

| 目标仓库 | 类型 | 标题 | 目录 |
| --- | --- | --- | --- |
| `openJiuwen-ai/agent-core` | Feature PR | `feat(store): add PGVectorStore implementing BaseVectorStore for LongTermMemory` | [pr1-agent-core-pgvector-base-store](upstream-prs/pr1-agent-core-pgvector-base-store/PR_DESCRIPTION.md) |
| `openJiuwen-ai/jiuwenswarm` | Bugfix PR + Issue | `fix(marketplace): avoid flagging LLM max_tokens config keys as sensitive credentials` + Windows Git LFS/LongPath 复现 Issue | [pr2-jiuwenswarm-publish-adapter-and-windows-clone](upstream-prs/pr2-jiuwenswarm-publish-adapter-and-windows-clone/PR_DESCRIPTION.md) |

---

## 三、运行全部生态资产与 PR 单测

```bash
pytest openjiuwen-assets -v
```
