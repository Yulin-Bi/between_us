# `privacy-scoped-memory-plugin`

> **openJiuwen Agentic Hub 原生插件（`package_type: "plugin"`） ｜ 版本：`1.3.0`**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 解决的社区痛点

结合 `openJiuwen/agent-memory` 的多作用域记忆管理能力，在真实的多人协作场景（亲密关系、家庭、医患、师生、HR-员工、律师-客户）中，生产应用还需要六项隐私治理原语：

1. **双域与 2A 分层记忆隔离守卫（`DualDomainMemoryGuard`）**：个人陪伴空间写入的本人长期记忆（`is_companion=True`）对本人所有空间可见，双人关系空间内的聊天记忆严格锁死在本空间内，共享空间记忆按 `active_space_id` 严格过滤，且 100% 禁止跨账号读取；
2. **用途级授权与双时态过滤**：只有获准用于当前 `purpose`、已确认、未撤销且未被替代（`superseded=False`）的记忆才能进入 LLM 上下文，同时在入窗前拦截 S3 强凭证；
3. **4 档离散重要性半衰期衰减（`DecayPolicy` / `IMPORTANCE_DECAY_PROFILES`）**：按 `identity/rule`（365 天，保底 0.85）、`preference/relation`（120 天，保底 0.60）、`knowledge/default`（45 天，保底 0.25）、`transient`（14 天，保底 0.15）分级衰减，避免陈旧偶发情绪覆盖长期核心偏好；
4. **单轮多记忆原子批处理（`plan_turn_batch` / `plan_turn_memory_batch`）**：单轮最多规划 3 条独立记忆操作（`remember` / `update` / `forget`），自动去重同一 `target_id` 与重复 `content`，单条命中 S3 凭据或越权约束时独立拦截，不连坐其余合法操作；
5. **跨轨原子遗忘规划（`plan_forget_batch` / `plan_atomic_forget_batch`）**：用户请求遗忘时同步定位个人 `chat` 与离线 `inferred` 双轨记录，杜绝“删了聊天记录但画像还在”的幽灵记忆，同时硬拦截单方越权删除 `shared_fact` 共享事实与其他双人空间记忆；
6. **白名单差集与零原文/S3 强凭证输出防火墙（`PrivacyFirewallRail`）**：步长为 1 的全偏移滑动窗口 n-gram 原文复述检测（支持 `allowed_texts` 白名单差集，避免公开确认稿误报）+ 条件句定长负向后瞻归因拦截（纯标准库 `re`，放行「如果一方需要…可顺延」类对称中立条件条款）+ 云密钥/JWT/Luhn 银行卡/18 位身份证号检测 + UUID/系统元数据清洗，区分隐私违规与格式超长的双兜底文案。

## 快速接入示例

```python
from rails.privacy_firewall_rail import (
    DecayPolicy,
    DualDomainMemoryGuard,
    PrivacyFirewallRail,
    ScopedMemoryRecord,
    plan_forget_batch,
    plan_turn_batch,
)
from tools.memory_boundary_tools import build_privacy_memory_tools

# 1. 上下文注入前过滤双域与 2A 陪伴记忆（含 4 档重要性衰减与双时态 superseded 拦截）
guard = DualDomainMemoryGuard(DecayPolicy())
filtered = guard.filter_for_context(
    records=[
        ScopedMemoryRecord(
            memory_id="m_companion",
            content="希望沟通时先倾听再给建议",
            scope_type="personal",
            owner_id="user_a",
            space_id="companion_a",
            is_companion=True,
            memory_kind="preference",
            importance_category="rule",
            confirmed=True,
            allowed_purposes=("personal_chat", "mediation"),
        ),
        ScopedMemoryRecord(
            memory_id="m_other_pair",
            content="另一段双人空间里的聊天记忆",
            scope_type="personal",
            owner_id="user_a",
            space_id="space_other",
            is_companion=False,
            allowed_purposes=("personal_chat",),
        ),
    ],
    viewer_id="user_a",
    purpose="personal_chat",
    active_space_id="space_ab",
)

# 2. 单轮多记忆原子批处理（上限 3 条、自动去重、单条凭据拦截不连坐）
batch = plan_turn_batch(
    [
        {"op": "forget", "target_id": "old_1"},
        {"op": "remember", "content": "晚上改喝温水不再喝咖啡"},
        {"op": "remember", "content": "周末喜欢晨跑 5 公里"},
    ],
    max_ops=3,
)

# 3. 注册输出侧 PrivacyFirewallRail（支持 allowed_texts 白名单差集）与 LocalFunction 工具
rail = PrivacyFirewallRail(
    private_sources=["我最近连续加班压力很大快撑不住了，周末想一起散步半小时"],
    allowed_texts=["周末想一起散步半小时"],
)
tools = build_privacy_memory_tools()
```

## 运行单元测试

```bash
pytest openjiuwen-assets/plugins/privacy-scoped-memory-plugin/tests/test_privacy_plugin.py -v
```
