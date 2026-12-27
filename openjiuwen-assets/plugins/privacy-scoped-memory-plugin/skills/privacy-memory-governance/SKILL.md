---
name: privacy-memory-governance
version: "1.3.0"
display_name: "双域隐私记忆治理技能"
description: "在多主体协作 Agent 中执行个人域/共享域与 2A 陪伴分层隔离、用途级授权与双时态 superseded 过滤、4 档重要性衰减、单轮多记忆原子批处理与跨轨遗忘规划，以及支持白名单差集与对称条件句放行的 S3 强凭证/全偏移零原文泄漏输出校验。"
author: "创意才是未来队 (Between Us / 知间)"
tags:
  - privacy
  - memory
  - guardrail
  - openjiuwen
---

# 双域隐私记忆治理技能（Privacy Memory Governance）

## 适用场景

当你的 openJiuwen Agent 同时服务于**个人陪伴空间**、**个人私密上下文**与**多方协作空间**（例如伴侣/家庭关系、医患随访、师生辅导、HR-员工沟通、律师-客户协作）时，使用本技能确保：

1. **双域与 2A 分层硬隔离**：个人陪伴空间写入的本人长期记忆（`is_companion=True`）对本人所有空间可见，双人关系空间内的聊天记忆严格锁死在本空间内；用户 A 的个人域记忆（无论是否 `is_companion`）100% 禁止进入用户 B 或公共协作上下文；
2. **用途级授权与双时态有效过滤**：仅注入明确授权给当前 `purpose`、已确认、未撤销且未被替代（`superseded=False`）的记忆；
3. **4 档重要性衰减、单轮多记忆原子批处理与跨轨遗忘**：按 `identity/rule`（365 天）、`preference/relation`（120 天）、`knowledge/default`（45 天）、`transient`（14 天）分级衰减；单轮最多执行 3 条独立记忆操作（自动去重同一 target ID 与重复 content，凭据拦截单条不连坐）；遗忘时同步清理本人聊天与离线画像双轨记录，硬拦截单方删除共享事实；
4. **白名单差集与输出零原文/强凭证泄漏**：通过 `PrivacyFirewallRail` 与 `audit_privacy_disclosure`（支持 `allowed_texts` 白名单差集与条件句定长负向后瞻），拦阻连续 n-gram 原文复述、单边归因指代、S3 强凭证（云密钥/JWT/Luhn 银行卡/身份证号）与内部 UUID/元数据，同时放行「如果一方需要…可顺延」类对称中立条件条款。

## 标准执行步骤

1. 在组装上下文前，调用 `DualDomainMemoryGuard.filter_for_context(records, viewer_id=..., purpose=..., active_space_id=...)` 或 `filter_scoped_memories` 工具，按 2A 分层隔离与衰减权重筛选记忆；
2. 单轮涉及多条记忆写入/改写/停用时，调用 `plan_turn_batch` / `plan_turn_memory_batch`（`max_ops=3`）自动去重并按条隔离凭据违规；
3. 用户请求遗忘特定记忆时，调用 `plan_atomic_forget_batch` 生成覆盖 `chat + inferred` 双轨的删除清单，自动拦截共享事实、跨用户记录及其他双人空间记录；
4. 将 `PrivacyFirewallRail(private_sources=..., allowed_texts=..., block_attribution=True, block_credentials=True)` 注册到 `ReActAgent` / `DeepAgent` 的 rails 列表；
5. 对外输出面向多方的总结或建议前，先调用 `audit_privacy_disclosure` 自检，确保 `passed == true` 后再发送。
