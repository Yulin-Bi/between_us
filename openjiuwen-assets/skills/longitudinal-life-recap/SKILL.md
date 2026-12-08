---
name: longitudinal-life-recap
version: "1.0.0"
display_name: "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)"
description: "结合 openJiuwen Workflow、TiktokenCounter 预算装配与 ACEMemory 反馈策略进化，对多周期备忘、情绪与行为记录执行跨维度关联分析与低说教感复盘。"
author: "创意才是未来队 (Between Us / 知间)"
tags:
  - recap
  - reflection
  - longitudinal-memory
  - self-evolving
  - openjiuwen
---

# 跨维度纵向复盘与低压力行动建议（Longitudinal Life Recap）

## 解决的问题

普通周期总结 Prompt 往往只把本周流水账按字数硬截断后复述一遍，存在三个通病：
1. **维度割裂**：待办/工作负荷与情绪波动分开统计，无法发现「连轴转加班 → 情绪紧绷」的真实因果；
2. **记忆短视**：每次只看当期或最多上一期，看不见跨周/跨月的成长轨迹；
3. **说教感强且不会进化**：用户觉得建议太鸡汤或时机不对时，系统下次仍原样输出。

本 Skill 提供完整可运行的 [scripts/longitudinal_recap.py](scripts/longitudinal_recap.py) 与严格输出契约 [references/recap_schema.json](references/recap_schema.json)，基于 openJiuwen 实现：
- **Token 感知分层预算装配**（`openjiuwen.core.context_engine.TiktokenCounter`）：按 40% 生活事件 / 35% 情绪日志 / 15% 过往多期复盘（最多 4 期）/ 10% 长期画像精准分配上下文预算；
- **跨维度关联 + 纵向趋势提炼**：输出 `cross_domain_connections` 与 `longitudinal_trend`；
- **自进化反馈闭环**：将用户对建议的 `helpful / not_helpful / not_now` 反馈自动蒸馏为可复用策略规则，使下一次建议语气与时机持续贴合个体偏好。

## 输入与输出契约

详见 [references/recap_schema.json](references/recap_schema.json) 与 [README.md](README.md)。

## 快速调用

```python
from scripts.longitudinal_recap import LongitudinalRecapSkill

skill = LongitudinalRecapSkill(api_key="YOUR_API_KEY")
result = await skill.generate_recap(
    period_label="2026 年第 49 周",
    memos=[{"content": "周二至周四连续加班赶版本", "kind": "todo"}],
    emotions=[{"mood": "疲惫", "content": "周四晚上感觉脑子转不动了"}],
    previous_reviews=[{"title": "第 48 周回顾", "summary": "上周开始尝试每晚早睡半小时"}],
    confirmed_memories=["偏好轻松自然的同伴语气，反感说教"],
)
```
