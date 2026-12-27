---
name: ace-playbook-ops
version: "1.2.0"
display_name: "ACE 策略库持久化操作指引"
description: "指导 Agent 按贝叶斯平滑效用与新鲜度衰减加载高分 ACE 策略规则，支持证据分级反馈写回、按工作区精准删除单条规则与 4 维闭集个人风格指引格式化。"
tags:
  - mcp
  - ace-memory
  - postgresql
  - openjiuwen
---

# ACE 策略库 MCP 工具使用规范

1. **生成前读取**：调用 `load_ace_playbook(workspace_id, limit=8)` 获取按 **贝叶斯先验平滑效用** `(pos + 2·baseline)/(pos + neg + 2)` 与 **30 天新鲜度衰减**（`0.7 * validity + 0.3 * freshness`）排序的活跃规则，对 7 天隔离期内的蒸馏规则预留可控探索名额（默认 1 席），自动屏蔽已降权（`harmful - helpful >= 3`）的失效策略。
2. **反馈后写回**：收到用户反馈（`helpful` / `not_helpful` / `not_now`）后，调用 `record_playbook_feedback` 按证据可信度（`user_feedback=1.0` / `implicit_accept=0.7` / `implicit_ignore=0.5` / `model_only=0.4`）更新 `applied_rule_ids`，支持开启 7 天归因去重防重复点击拉偏，并落库归一化去重后的蒸馏新规则。
3. **精准删除与清理审计**：用户要求移除某条建议偏好时，调用 `delete_playbook_rule(workspace_id, rule_id)` 仅在当前工作区精准删除并返回 `{"deleted": bool}`；定期清理持续被否决的非种子规则使用 `prune_harmful_rules`，统计审计使用 `export_playbook_snapshot`。
4. **个人风格闭集指引**：单人陪伴/复盘/主动关怀场景使用 `format_personal_style_guidance(rows, max_rules=4, max_chars=80)` 将 `verbosity` / `empathy_ratio` / `recap_tone` / `proactive_timing` 4 维闭集行按贝叶斯效用选出每维最优中文风格提示，确保零内部 ID、UUID 与凭据外泄。
