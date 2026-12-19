---
name: proactive-low-pressure-care-swarm
version: "1.0.0"
kind: team-skill
display_name: "低打扰主动关怀与防疲惫门禁蜂群技能 (Proactive Low-Pressure Care SwarmSkill)"
description: "面向主动关怀型 Agent 的三角色蜂群协作技能：由信号观察员、防疲惫门禁治理员与低压文案撰写员分工协同，强制执行多条跨日门槛、发送时间窗、冷却间隔与接收方暂停门禁，从根源避免过度打扰与说教感。"
author: "创意才是未来队 (Between Us / 知间)"
tags:
  - teamskills
  - swarm-skill
  - proactive-care
  - anti-fatigue
  - cooling-gate
  - openjiuwen
roles:
  - id: signal_observer
    name: "信号观察员 (Signal Observer)"
    responsibility: "聚合最近周期的情绪、待办负荷与互动节律，过滤过期/删除事件并剥离原文与 UUID，输出抽象负荷信号。"
  - id: gate_governor
    name: "防疲惫门禁治理员 (Anti-Fatigue Gate Governor)"
    responsibility: "执行多条跨日门槛（>=3 条且跨 >=2 个自然日）、每日发送时间窗、最小冷却间隔（默认 48h）、接收方反馈暂停期与同窗去重门禁，精确区分「待满足门槛」与「可发送」。"
  - id: care_composer
    name: "低压关怀撰写员 (Low-Pressure Care Composer)"
    responsibility: "遵循宁缺毋滥原则，在疲惫/高压时优先生成 5–15 分钟超轻放松小邀请（invitation），常态不强行推送，并通过反说教与防归因审计。"
---

# 低打扰主动关怀与防疲惫门禁蜂群技能（Proactive Low-Pressure Care SwarmSkill）

## 解决什么问题

主动触达型 Agent（情感陪伴、健康随访、学习督促、员工倦怠关怀）最容易翻车的三个问题：
1. **过度打扰**：刚写一条小事就疯狂弹推送，造成通知疲惫；
2. **不合时宜**：深夜打扰，或在对方刚点过「暂时不需要」后继续反复推送；
3. **机器腔与说教感**：「根据您的情绪日志检测到您近期焦虑，建议您立即调整作息」。

本 SwarmSkill 把主动关怀拆解为 **3 个协作角色**，完整可运行实现见 [scripts/proactive_care_swarm.py](scripts/proactive_care_swarm.py)，默认策略配置见 [references/gate_policy.json](references/gate_policy.json)，详细用法见 [README.md](README.md)。

## 三角色蜂群协作链路

1. **`signal_observer`（信号观察员）**：清洗近 14 天有效记录，按目标时区（默认 `Asia/Shanghai`）统计活跃天数、情绪压力密度与待办积压度，不向后续环节泄漏原始敏感文本。
2. **`gate_governor`（防疲惫门禁治理员）**：顺序评估 6 道硬性门禁（授权开关、最少条数、跨自然日数、每日发送窗口、冷却间隔、接收方暂停期）。未满足任意门禁时直接拦截并给出 `blocking_reasons` 与 `next_eligible_at`，绝不误触发。
3. **`care_composer`（低压关怀撰写员）**：仅在门禁全部放行且存在真实关怀信号时生成简短自然文案（`invitation` 或 `message`），并强制通过反说教、防机器腔与零 UUID 校验。
