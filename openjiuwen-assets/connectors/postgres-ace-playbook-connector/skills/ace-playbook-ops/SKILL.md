---
name: ace-playbook-ops
version: "1.0.0"
display_name: "ACE 策略库持久化操作指引"
description: "指导 Agent 在生成建议前加载高分 ACE 策略规则，并在收到用户反馈后写回计分与去重蒸馏规则。"
tags:
  - mcp
  - ace-memory
  - postgresql
  - openjiuwen
---

# ACE 策略库 MCP 工具使用规范

1. **生成前读取**：调用 `load_ace_playbook(workspace_id, limit=8)` 获取按 `helpful - 1.5 * harmful` 排序的活跃规则，自动跳过已被降权（`harmful - helpful >= 3`）的失效策略。
2. **反馈后写回**：收到用户反馈（`helpful` / `not_helpful` / `not_now`）后，调用 `record_playbook_feedback` 更新本次引用的 `applied_rule_ids` 计分，并写入提炼出的通用规则（自动执行归一化去重与容量上限控制）。
3. **定期清理与审计**：可调用 `prune_harmful_rules` 清理持续被否决的非种子规则，或通过 `export_playbook_snapshot` 导出零 PII 分布统计。
