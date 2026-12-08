# `neutral-privacy-mediator`

> **openJiuwen Agentic Hub 专家模板（`package_type: "agent_template"`）**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 解决的问题

在伴侣协商、室友公约、家庭安排或跨团队排期冲突中，直接把双方私密抱怨交给普通聊天机器人，极易出现两个问题：
1. **隐私穿帮**：AI 直接引用「一方提到你太自私 / 对方抱怨加班太多」，激化矛盾；
2. **多 Agent 对抗死循环**：为双方各自建代理互相拉扯，既耗 Token 又容易跑偏。

`neutral-privacy-mediator` 基于 `openjiuwen.core.workflow.Workflow` 实现确定性 4 段流水线：`Start -> SanitizeBriefs -> NeutralMediate -> PrivacyAudit (with Auto-Redaction Retry) -> End`，低延迟、可审计、零原文泄漏。

## 快速运行

```python
import asyncio
from workflow.mediator_workflow import NeutralPrivacyMediatorExpert

async def main():
    expert = NeutralPrivacyMediatorExpert(api_key="YOUR_DEEPSEEK_KEY")
    result = await expert.mediate(
        briefs=[
            {"approved_brief": "这周连续加班太累，周六上午只想睡到自然醒，不想赶行程。"},
            {"approved_brief": "好久没一起出门了，希望周六能一起散步吃顿饭。"},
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
