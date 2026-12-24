---
name: privacy-memory-governance
version: "1.1.0"
display_name: "双域隐私记忆治理技能"
description: "在多主体协作 Agent 中执行个人域/共享域记忆隔离、用途级授权检查、时间衰减排序与全偏移零原文泄漏输出校验（区分隐私违规与格式超长兜底）。"
author: "创意才是未来队 (Between Us / 知间)"
tags:
  - privacy
  - memory
  - guardrail
  - openjiuwen
---

# 双域隐私记忆治理技能（Privacy Memory Governance）

## 适用场景

当你的 openJiuwen Agent 同时服务于**个人私密上下文**与**多方协作空间**（例如伴侣/家庭关系、医患随访、师生辅导、HR-员工沟通、律师-客户协作）时，使用本技能确保：

1. **双域硬隔离**：用户 A 的个人域记忆（`scope_type="personal"`）绝不进入用户 B 或公共协作上下文；
2. **用途级授权（Purpose-Scoped Consent）**：仅注入明确授权给当前场景（`purpose`）的已确认记忆；
3. **时间衰减与可遗忘**：推断型习惯随半衰期自然衰减，已撤销或待确认记忆零注入；
4. **输出零原文泄漏**：通过 `PrivacyFirewallRail` 与 `audit_privacy_disclosure` 拦阻连续 n-gram 原文复述、归因指代（「一方提到 / 对方抱怨」）与内部 UUID/元数据。

## 标准执行步骤

1. 在组装上下文前，调用 `DualDomainMemoryGuard.filter_for_context(records, viewer_id=..., purpose=..., active_space_id=...)` 过滤并按衰减权重排序记忆；
2. 将 `PrivacyFirewallRail(private_sources=..., block_attribution=True)` 注册到 `ReActAgent` / `DeepAgent` 的 rails 列表；
3. 当需要输出面向多方的总结或建议时，先调用工具 `audit_privacy_disclosure` 进行自检，确保 `passed == true` 后再对外发送。
