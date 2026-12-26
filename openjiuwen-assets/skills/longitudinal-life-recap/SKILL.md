---
name: longitudinal-life-recap
version: "1.1.0"
display_name: "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)"
description: "结合 openJiuwen Workflow、零额外 LLM 的 L0/L1/L2 抽取式分层摘要、TiktokenCounter 优雅降级装填与源版本指纹缓存，对多周期备忘、情绪与长期画像执行跨维度关联分析与低说教感复盘。"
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

普通周期总结 Prompt 往往只把本周流水账按字数或固定条数硬截断后复述一遍，存在三个通病：
1. **维度割裂**：待办/工作负荷与情绪波动分开统计，无法发现「连轴转加班 → 情绪紧绷」的真实因果；
2. **记忆短视与硬截断丢失**：固定条数截断会直接丢掉更早的历史轨迹或文末更正；
3. **说教感强且不会进化**：用户觉得建议太鸡汤或时机不对时，系统下次仍原样输出。

本 Skill 提供完整可运行的 [scripts/longitudinal_recap.py](scripts/longitudinal_recap.py) 与严格输出契约 [references/recap_schema.json](references/recap_schema.json)，基于 openJiuwen 实现：
- **零额外 LLM 的 L0/L1/L2 分层抽取摘要**：对长记录自动提取 L0（首句主题）与 L1（保留「更正/改为/取消」等关键修正子句的抽取摘要），零额外模型调用开销；
- **`L2 → L1 → L0` 优雅降级预算装填**（`openjiuwen.core.context_engine.TiktokenCounter`）：按 35% 生活事件 / 30% 情绪日志 / 20% 过往多期复盘 / 15% 长期画像动态压缩降级而非硬截断；
- **源版本指纹缓存（`ProfileSummaryCache`）**：绑定来源 `{id, version}` 集合的 SHA-256 指纹，任意编辑、遗忘或撤权时立即失效；
- **跨维度关联 + 纵向趋势与自进化反馈闭环**：输出 `cross_domain_connections` 与 `longitudinal_trend`，并注入由 `ACEMemory` 蒸馏的策略规则持续贴合个体偏好。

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
