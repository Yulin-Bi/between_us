---
name: neutral-mediation
version: "1.0.0"
display_name: "隐私守护型客观第三方调解技能"
description: "对多方受权诉求执行匿名化清洗、单一客观第三方权衡与零原文泄漏自检重写，生成可执行平衡提案。"
author: "创意才是未来队 (Between Us / 知间)"
tags:
  - mediation
  - negotiation
  - privacy
  - openjiuwen
---

# 隐私守护型客观第三方调解技能

## 设计哲学

不同于容易陷入无休止拉扯或高延迟的「双 Agent 辩论对抗」，本技能采用**单一客观第三方确定性工作流**：

1. **匿名脱敏输入**：抹除身份标签，统一映射为 `视角 1 / 视角 2 / ...` 与 `shared_facts`；
2. **单一中立权衡**：通过 `openjiuwen.core.workflow.Workflow` + `JsonOutputParser` 生成结构化提案（标题、共同视角总结、权衡依据、1–6 条可执行步骤）；
3. **自动隐私审计与重写**：调用 `audit_mediation_output` 检查 8-gram 原文复述、归因指代与 UUID；若命中则自动附带违规原因执行一次脱敏重写。
