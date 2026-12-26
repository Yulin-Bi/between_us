---
name: ace-playbook-ops
version: "1.1.0"
display_name: "ACE 策略库持久化操作指引"
description: "指导 Agent 按贝叶斯平滑效用与新鲜度衰减加载高分 ACE 策略规则，并在收到用户反馈后执行证据分级与去重写回。"
tags:
  - mcp
  - ace-memory
  - postgresql
  - openjiuwen
---

# ACE 策略库 MCP 工具使用规范

1. **生成前读取**：调用 `load_ace_playbook(workspace_id, limit=8)` 获取按 **贝叶斯先验平滑效用** `(pos + 2·baseline)/(pos + neg + 2)` 与 **30 天新鲜度衰减**（`0.7 * validity + 0.3 * freshness`）排序的活跃规则，对 7 天隔离期内的蒸馏规则预留可控探索名额（默认 1 席），自动屏蔽已降权（`harmful - helpful >= 3`）的失效策略。
2. **反馈后写回**：收到用户反馈（`helpful` / `not_helpful` / `not_now`）后，调用 `record_playbook_feedback` 按证据可信度（`user_feedback=1.0` / `implicit_accept=0.7` / `implicit_ignore=0.5` / `model_only=0.4`）更新 `applied_rule_ids`，支持开启 7 天归因去重防重复点击拉偏，并落库归一化去重后的蒸馏新规则。
3. **定期清理与审计**：可调用 `prune_harmful_rules` 清理持续被否决的非种子规则，或通过 `export_playbook_snapshot` 导出零 PII 分布统计与各分区贝叶斯基线。
