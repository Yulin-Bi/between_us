---
name: longitudinal-life-recap
version: "1.2.0"
display_name: "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)"
description: "结合 openJiuwen Workflow、双轨记录门限、28 天 skipped 窗口顺延、memo/emotion 双视角与个人风格融入、零额外 LLM 的 L0/L1/L2 分层摘要、TiktokenCounter 优雅降级装填与 0.65 bigram 尾段语义去重，输出高连续性低压力复盘。"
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

普通周期总结 Prompt 往往只把本周流水账按字数或固定条数硬截断后复述一遍，存在五个通病：
1. **维度割裂与视角雷同**：待办/工作负荷与情绪波动混为一谈或完全割裂，且多主题复盘来信容易写得千篇一律；
2. **低频长文被门槛误拒、跳过周期内容丢失**：固定条数门限容易拦掉字数充实的深度长记录，跳过一次后未复盘记录也会被丢弃；
3. **记忆短视与硬截断丢失**：固定条数截断会直接丢掉更早的历史轨迹或文末更正；
4. **正文与尾段反复复述**：模型把同一观察同时塞进正文、跨维度关联和纵向趋势里，导致阅读冗长重复；
5. **说教感强且不会进化**：用户觉得建议太鸡汤或语气不对时，系统下次仍原样输出。

本 Skill 提供完整可运行的 [scripts/longitudinal_recap.py](scripts/longitudinal_recap.py) 与严格输出契约 [references/recap_schema.json](references/recap_schema.json)，基于 openJiuwen 实现：
- **双轨记录门限（`evaluate_recap_gate`）**：满足「`>=4` 条且 `>=60` 字」**或**「`>=2` 条且 `>=180` 字」均放行，兼顾高频短记与低频长文；
- **28 天 `skipped` 窗口顺延（`compute_rollover_start`）**：承接上一跳过周期的未复盘记录，同时受 28 天回看上限与授权起点 `processing_since` 双重钳制；
- **双视角分化（`scope`）与个人风格融入（`style_guidance`）**：区分 `memo`（行动/节奏回顾）、`emotion`（心情/情感流动）与 `combined`（跨维度综合），按视角动态倾斜预算并安全注入脱敏后的个人风格手册；
- **零额外 LLM 的 L0/L1/L2 分层抽取摘要与优雅降级装填**（`TiktokenCounter`）：保留「更正/改为/取消」修正子句，突破固定期数与条数上限；
- **0.65 bigram 尾段语义去重（`assemble_recap_summary`）**：自动剔除与正文重复的跨维度呼应和纵向趋势尾段；
- **源版本指纹缓存（`ProfileSummaryCache`）**：绑定来源 `{id, version}` 集合的 SHA-256 指纹，任意编辑、遗忘或撤权时立即失效。

## 输入与输出契约

详见 [references/recap_schema.json](references/recap_schema.json) 与 [README.md](README.md)。

## 快速调用

```python
from datetime import datetime, timezone
from scripts.longitudinal_recap import (
    LongitudinalRecapSkill,
    assemble_recap_summary,
    compute_rollover_start,
    evaluate_recap_gate,
)

eligible, count, chars = evaluate_recap_gate([
    {"content": "周二到周四连续交付核心模块，晚上虽然很疲惫但把节奏稳住了。" * 3},
    {"content": "周五主动推掉了不必要的会议，留出半天整理下周优先级并去散了步。" * 3},
])

window_start = compute_rollover_start(
    period_start=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc),
    prev_skipped_start=datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc),
    processing_since=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
    max_days=28,
)

skill = LongitudinalRecapSkill(api_key="YOUR_API_KEY")
result = await skill.generate_recap(
    scope="memo",
    period_label="2026 年第 49 周",
    memos=[{"content": "周二至周四连续加班赶版本", "kind": "todo"}],
    emotions=[{"mood": "疲惫", "content": "周四晚上感觉脑子转不动了"}],
    previous_reviews=[{"scope": "memo", "title": "第 48 周回顾", "summary": "上周开始尝试每晚早睡半小时"}],
    confirmed_memories=["偏好轻松自然的同伴语气，反感说教"],
    style_guidance=["表达篇幅偏精简凝练，重点直截了当，不铺陈长段。"],
)
final_body = assemble_recap_summary(
    result.letter["summary"],
    result.letter["cross_domain_connections"],
    result.letter["longitudinal_trend"],
)
```
