---
name: neutral-mediation
version: "1.2.0"
display_name: "隐私守护型客观第三方调解技能"
description: "对多方受权诉求执行匿名化清洗、逗号级公开/保密分句、allowed_texts 公开白名单差集审计、对称条件句放行、单边归因拦截与 JSON 容错/自动脱敏重写。"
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

1. **匿名脱敏与逗号级可见性分层**：抹除身份标签映射为 `视角 1 / 视角 2`，按句号与逗号精细拆分公开诉求（`needs_summary` / `shared_original` / `revision_feedback` 公开分句）与未共享私密分句（`private_context_only` / `withheld_clauses`），避免将公共时间与预算拖入保密黑名单；
2. **单一中立权衡与 JSON 容错**：通过 `openjiuwen.core.workflow.Workflow` + `JsonOutputParser` 生成结构化提案（标题、共同视角总结、权衡依据、1–6 条可执行步骤），优雅剥离 ` ```json ` 代码围栏并支持格式校验重试；
3. **白名单差集隐私审计与自动重写**：调用 `audit_private_disclosure`（兼容别名 `audit_mediation_output`）传入 `allowed_texts`，对未共享私密分句执行步长为 1 的 8-gram/6-gram 查重、敏感类别泄漏防护、条件句负向后瞻归因拦截与 UUID/内部字段校验；命中违规自动附带原因重写。
