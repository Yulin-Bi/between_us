# `neutral-privacy-mediator`

> **openJiuwen Agentic Hub 专家模板（`package_type: "agent_template"`）**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 解决的问题

在伴侣协商、室友公约、家庭安排或跨团队排期冲突中，直接把双方私密抱怨交给普通聊天机器人，极易出现两个问题：
1. **隐私穿帮**：AI 直接引用「一方提到你太自私 / 对方抱怨加班太多」，激化矛盾；
2. **多 Agent 对抗死循环**：为双方各自建代理互相拉扯，既耗 Token 又容易跑偏。

`neutral-privacy-mediator`（`v1.2.0`）基于 `openjiuwen.core.workflow.Workflow` 实现确定性 4 段流水线：`Start -> SanitizeBriefs -> NeutralMediate -> PrivacyAudit (with Auto-Redaction Retry) -> End`，低延迟、可审计、零原文泄漏：

- **公开白名单差集与逗号级精细分句（`v1.2.0`）**：`audit_private_disclosure` 支持 `allowed_texts` 白名单差集，`withheld_clauses` 与 `public_intent` 按句号/换行及逗号精细拆分公开约定与保密分句（保留如 `1,500` 的数字逗号）。双方确认的 `approved_brief`、授权共享原稿及公开 `revision_feedback` 分句进入 `allowed_texts`，确保公共时间/地点/预算绝不误报，同时 100% 拦住未共享私密理由。
- **对称条件句放行与单边归因拦截（`v1.2.0`）**：`_ATTRIBUTION_RE` 增加条件句负向后瞻，不再误拦「如果一方需要临时加班，可顺延至次日」等对称中立兜底条款，同时持续拦截「一方觉得 / 一方私下表示 / 根据对方记录 / 另一方希望」等单边归因泄漏。
- **JSON 代码围栏容错与重试（`v1.2.0`）**：自动剥离 ` ```json ` 代码块围栏，在 JSON 解析或结构校验失败时自动携带纠偏提示重试，减少无效降级。

## 快速运行

```python
import asyncio
from workflow.mediator_workflow import NeutralPrivacyMediatorExpert

async def main():
    expert = NeutralPrivacyMediatorExpert(api_key="YOUR_DEEPSEEK_KEY")
    result = await expert.mediate(
        briefs=[
            {
                "approved_brief": "希望周六下午两点在滨江公园散步，人均预算不超过 150 元。",
                "original_brief": "这周加班太累只想去滨江公园吹吹风。",
                "share_with_peer": True,
                "share_original": True,
            },
            {
                "approved_brief": "同意周六下午两点在滨江公园，预算 150 元内可以。",
                "private_original": "最近打算秘密报班学摄影，先别告诉对方。",
                "share_with_peer": False,
            },
        ],
        shared_facts=["双方都偏爱低压力、不赶时间的周末安排"],
    )
    print(result.proposal)
    print(result.privacy_audit)

asyncio.run(main())
```

## 运行单元测试

```bash
pytest tests/test_neutral_mediator_expert.py -v
```
