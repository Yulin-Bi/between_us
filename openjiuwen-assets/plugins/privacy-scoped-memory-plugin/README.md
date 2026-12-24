# `privacy-scoped-memory-plugin`

> **openJiuwen Agentic Hub 原生插件（`package_type: "plugin"`）**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 解决的社区痛点

`openjiuwen.core.memory.LongTermMemory` 原生支持按 `scope_id + user_id` 分区，但在真实的多人协作场景（亲密关系、家庭、医患、师生、HR-员工、律师-客户）中，仍缺少四项生产级隐私治理原语：

1. **双域记忆隔离守卫（`DualDomainMemoryGuard`）**：确保个人私密记忆绝不串域进入他人上下文，且共享空间记忆严格按 `active_space_id` 边界过滤；
2. **用途级授权与撤销（Purpose-Scoped Consent）**：只有获准用于当前 `purpose`、已确认且未撤销的记忆才能进入 LLM 上下文；
3. **差异化时间衰减（`DecayPolicy`）**：推断型模式按半衰期（默认 45 天）衰减权重，用户主动确认的核心偏好保留保底权重（0.85），避免「陈旧偶发情绪覆盖长期偏好」；
4. **零原文泄漏输出防火墙（`PrivacyFirewallRail`，`v1.1.0`）**：基于步长为 1 的全偏移滑动窗口 n-gram 原文复述检测 + 精准逐人归因拦截（不误杀普通中性表达“对方提到”）+ UUID/系统元数据清洗，并区分隐私违规与超长/控制字符格式异常的双兜底文案，不误杀正常数字与建设性方案（例如「每周留出 30 分钟散步」）。

## 快速接入示例

```python
from datetime import datetime, timezone
from rails.privacy_firewall_rail import (
    DecayPolicy,
    DualDomainMemoryGuard,
    PrivacyFirewallRail,
    ScopedMemoryRecord,
)
from tools.memory_boundary_tools import build_privacy_memory_tools

# 1. 上下文注入前过滤双域记忆
guard = DualDomainMemoryGuard(DecayPolicy(inferred_half_life_days=45.0))
filtered = guard.filter_for_context(
    records=[
        ScopedMemoryRecord(
            memory_id="m1",
            content="希望沟通时先倾听再给建议",
            scope_type="personal",
            owner_id="user_a",
            memory_kind="preference",
            confirmed=True,
            allowed_purposes=("personal_chat", "mediation"),
        ),
        ScopedMemoryRecord(
            memory_id="m2",
            content="另一位成员的私密情绪笔记",
            scope_type="personal",
            owner_id="user_b",
            allowed_purposes=("personal_chat",),
        ),
    ],
    viewer_id="user_a",
    purpose="personal_chat",
)
# filtered.allowed 仅包含 m1，m2 因 CROSS_USER_PERSONAL_ISOLATION 被硬拦截

# 2. 注册输出侧 PrivacyFirewallRail 与 LocalFunction 工具到 openJiuwen Agent
rail = PrivacyFirewallRail(private_sources=["我最近连续加班压力很大快撑不住了"])
tools = build_privacy_memory_tools()
```

## 运行单元测试

```bash
pytest tests/test_privacy_plugin.py -v
```
