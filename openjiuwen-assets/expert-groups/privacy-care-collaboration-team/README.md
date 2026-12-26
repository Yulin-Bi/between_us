# 多主体隐私协作与自进化关怀专家团 (`privacy-care-collaboration-team`)

> **资产类型**：`agent_group`（openJiuwen Agentic Hub 专家团） ｜ **版本**：`1.1.0`

## 解决什么问题

在亲密关系、家庭照护、医患随访、团队协作等**多主体共享空间**里，单一 Agent 很容易把“一对一私密倾诉”、“跨成员温柔提醒”和“冲突分歧调解”混在同一个上下文里，导致隐私串味或越权代发。

本专家团按 openJiuwen `agent_group` 规范封装了 3 个分工明确、共用严格隐私边界的专家成员与 1 项共享路由技能：

| 成员 ID | 角色 | 核心职责与可执行模块 |
| --- | --- | --- |
| `leader` | 协作总控官 | `tools/team_coordinator.py`：域隔离路由（`solo_private` / `shared_space`）、最小必要上下文裁剪、UUID 脱敏 |
| `companion_listener` | 日常陪伴倾听员 | `tools/draft_action_tools.py`：确认门控草案账本，支持新轮次自动作废旧未确认草案（`superseded`） |
| `care_strategist` | 关系策略关怀师 | `tools/strategy_advisor.py`：基于贝叶斯效用平滑（`k=2.0`）、30 天新鲜度衰减与 7 天探索名额的 ACE 策略优先级合并，以及反说教/防归因审计 |

## 快速验证

```bash
pytest openjiuwen-assets/expert-groups/privacy-care-collaboration-team/tests -v
```
