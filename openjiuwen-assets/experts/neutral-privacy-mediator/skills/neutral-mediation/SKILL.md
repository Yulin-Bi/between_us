---
name: neutral-mediation
version: "1.1.0"
display_name: "隐私守护型客观第三方调解技能"
description: "对多方受权诉求执行匿名化清洗、区分公开确认稿/授权原稿与未共享私密原稿、单一客观第三方权衡与全偏移零原文泄漏自检重写。"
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

1. **匿名脱敏与可见性分层**：抹除身份标签映射为 `视角 1 / 视角 2`，将已确认公开稿（`needs_summary`）及授权对方可见的原稿（`shared_original`）与仅供调解参考的未共享私密原稿（`private_context_only`）严格隔离；
2. **单一中立权衡**：通过 `openjiuwen.core.workflow.Workflow` + `JsonOutputParser` 生成结构化提案（标题、共同视角总结、权衡依据、1–6 条可执行步骤），自然保留双方已确认的地点、时间与预算；
3. **全偏移隐私审计与自动重写**：调用 `audit_mediation_output` 对未共享私密原稿与单方修改意见执行步长为 1 的 8-gram 查重、逐人归因拦截与 UUID 校验；若命中则自动附带违规原因执行一次脱敏重写。
