---
name: team-privacy-routing
version: "1.2.0"
display_name: "多主体专家团隐私路由规范"
description: "指导专家团在纯个人域、协作空间与中立调解之间按最小必要上下文执行任务交接、四类确认门控草案（剥离内部 target_id）与贝叶斯 ACE 策略排序、单条规则删除及输出隐私防火墙校验。"
tags:
  - routing
  - privacy
  - multi-agent
  - openjiuwen
---

# 多主体专家团隐私路由规范

1. **纯个人域绝对隔离**：`scope_mode = solo_private` 时只路由到 `companion_listener`，剔除全部 `shared_*` / `peer_*` 字段，并禁止生成跨人写操作草案（`wish_card`），同时允许个人随记（`memo`）与待办勾选/重开（`todo_complete`）确认草案。
2. **关怀策略脱敏交接与输出隐私防火墙**：路由至 `care_strategist` 时剥离 `raw_private_notes` / `private_draft` 等原始笔记，仅传递趋势信号、共同记忆、脱敏后的可选 `personal_style_guidance` 与按贝叶斯效用平滑 + 30 天新鲜度衰减排序的 ACE 策略规则；支持按工作空间单条移除规则（`delete_rule`），且最终输出必须通过防原文/归因/UUID 泄露的隐私防火墙校验。
3. **实质分歧升级调解**：检测到双方立场冲突时发出 `mediation_handoff` 交接信封，仅允许传递双方各自确认的摘要（`approved_briefs`）。
4. **未确认草案自动覆盖与内部 ID 剥离**：用户未点击确认就继续对话或改写需求时，自动将上一轮 `pending` 草案置为 `superseded`；所有面向客户端的草案卡片严格剥离内部 `target_id` / `targetId`，杜绝 UUID 外泄。
