# 多主体隐私协作与自进化关怀专家团 (`privacy-care-collaboration-team`)

> **资产类型**：`agent_group`（openJiuwen Agentic Hub 专家团） ｜ **版本**：`1.2.0`

## 解决什么问题

在亲密关系、家庭照护、医患随访、团队协作等**多主体共享空间**里，单一 Agent 很容易把“一对一私密倾诉”、“跨成员温柔提醒”和“冲突分歧调解”混在同一个上下文里，导致隐私串味或越权代发。

本专家团按 openJiuwen `agent_group` 规范封装了 3 个分工明确、共用严格隐私边界的专家成员与 1 项共享路由技能：

| 成员 ID | 角色 | 核心职责与可执行模块 |
| --- | --- | --- |
| `leader` | 协作总控官 | `tools/team_coordinator.py`：域隔离路由（`solo_private` / `shared_space`）、最小必要上下文裁剪（含受控 `personal_style_guidance` 透传）、UUID 脱敏 |
| `companion_listener` | 日常陪伴倾听员 | `tools/draft_action_tools.py`：支持 `todo` / `memo` / `todo_complete`（勾选/重开）/ `wish_card` 四类确认门控草案，新轮次自动作废旧未确认草案（`superseded`），并严格剥离内部 `target_id` 防 UUID 外泄 |
| `care_strategist` | 关系策略关怀师 | `tools/strategy_advisor.py`：贝叶斯效用平滑（`k=2.0`）、30 天新鲜度衰减与 7 天探索名额 ACE 排序，支持工作空间隔离的单条规则移除 `delete_rule(workspace_id, rule_id)`、可选 `personal_style_guidance` 透传，以及防原文/归因/UUID 泄露的输出隐私防火墙校验 |

## v1.2.0 升级亮点

- **四类确认门控草案与内部 ID 剥离**：`DraftKind` 扩展为 `Literal["todo", "memo", "todo_complete", "wish_card"]`，支持随记草案和待办勾选/重开草案；`to_public_dict()`、`strip_internal_target_id()` 与 `public_pending()` 严格剥离 `target_id`/`targetId`，防止数据库 UUID 泄露到客户端或模型文本。
- **单条 ACE 规则治理**：新增按工作空间隔离的 `StrategyPlaybookStore` 与 `delete_rule(workspace_id, rule_id)`，允许用户按需删除单条已演进的关怀策略规则，绝不跨空间误删。
- **个人风格透传与输出隐私防火墙**：`merge_playbook_with_priority` / `StrategyContext` 支持可选 `personal_style_guidance` 脱敏透传；新增 `audit_care_output` 与增强版 `audit_care_tone`，统一拦截私人原文片段（支持 `allowed_texts` 白名单差集）、单边归因（放行对称条件句）、内部元数据与原始 UUID。

## 快速验证

```bash
pytest openjiuwen-assets/expert-groups/privacy-care-collaboration-team/tests -v
```
