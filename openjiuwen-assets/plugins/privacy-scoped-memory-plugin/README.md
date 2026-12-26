# `privacy-scoped-memory-plugin`

> **openJiuwen Agentic Hub 原生插件（`package_type: "plugin"`） ｜ 版本：`1.2.0`**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 解决的社区痛点

结合 `openJiuwen/agent-memory` 的多作用域记忆管理能力，在真实的多人协作场景（亲密关系、家庭、医患、师生、HR-员工、律师-客户）中，生产应用还需要五项隐私治理原语：

1. **双域记忆隔离守卫（`DualDomainMemoryGuard`）**：确保个人私密记忆绝不串域进入他人上下文，且共享空间记忆严格按 `active_space_id` 边界过滤；
2. **用途级授权与双时态过滤**：只有获准用于当前 `purpose`、已确认、未撤销且未被替代（`superseded=False`）的记忆才能进入 LLM 上下文，同时在入窗前拦截 S3 强凭证；
3. **4 档离散重要性半衰期衰减（`DecayPolicy` / `IMPORTANCE_DECAY_PROFILES`）**：按 `identity/rule`（365 天，保底 0.85）、`preference/relation`（120 天，保底 0.60）、`knowledge/default`（45 天，保底 0.25）、`transient`（14 天，保底 0.15）分级衰减，避免陈旧偶发情绪覆盖长期核心偏好；
4. **跨轨原子遗忘规划（`plan_forget_batch` / `plan_atomic_forget_batch`）**：用户请求遗忘时同步定位个人 `chat` 与离线 `inferred` 双轨记录，杜绝“删了聊天记录但画像还在”的幽灵记忆，同时硬拦截单方越权删除 `shared_fact` 共享事实；
5. **零原文与 S3 强凭证输出防火墙（`PrivacyFirewallRail`）**：步长为 1 的全偏移滑动窗口 n-gram 原文复述检测 + 精准逐人归因拦截 + 云密钥/JWT/Luhn 银行卡/18 位身份证号检测 + UUID/系统元数据清洗，区分隐私违规与格式超长的双兜底文案，不误杀正常数字与建设性方案。

## 快速接入示例

```python
from rails.privacy_firewall_rail import (
    DecayPolicy,
    DualDomainMemoryGuard,
    PrivacyFirewallRail,
    ScopedMemoryRecord,
    plan_forget_batch,
)
from tools.memory_boundary_tools import build_privacy_memory_tools

# 1. 上下文注入前过滤双域记忆（含 4 档重要性衰减与双时态 superseded 拦截）
guard = DualDomainMemoryGuard(DecayPolicy())
filtered = guard.filter_for_context(
    records=[
        ScopedMemoryRecord(
            memory_id="m1",
            content="希望沟通时先倾听再给建议",
            scope_type="personal",
            owner_id="user_a",
            memory_kind="preference",
            importance_category="rule",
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

# 2. 注册输出侧 PrivacyFirewallRail 与 LocalFunction 工具到 openJiuwen Agent
rail = PrivacyFirewallRail(private_sources=["我最近连续加班压力很大快撑不住了"])
tools = build_privacy_memory_tools()
```

## 运行单元测试

```bash
pytest openjiuwen-assets/plugins/privacy-scoped-memory-plugin/tests/test_privacy_plugin.py -v
```
