---
name: proactive-low-pressure-care-swarm
version: "1.1.0"
kind: team-skill
display_name: "低打扰主动关怀与防疲惫门禁蜂群技能 (Proactive Low-Pressure Care SwarmSkill)"
description: "面向主动关怀型 Agent 的三角色蜂群协作技能：由信号观察员、防疲惫门禁治理员与低压文案撰写员分工协同，强制执行独立主动关怀总开关、6 个温柔评估时段、72h 发卡冷却、新强负面绕过 24h 评估冷却、未回应邀请 7 天自动过期解阻与脱敏待办/个人风格手册适配，从根源避免过度打扰、信息泄漏与说教感。"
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
    responsibility: "聚合最近周期的情绪、脱敏未完成待办摘要（至多 5 条、每条 <=60 字、剥离 UUID 与强凭据）及个人风格指引（style_guidance），过滤过期/删除事件并标记新强负面情绪时间线。"
  - id: gate_governor
    name: "防疲惫门禁治理员 (Anti-Fatigue Gate Governor)"
    responsibility: "执行独立 care_enabled 总开关与授权门禁、多条跨日门槛（>=3 条且跨 >=2 个自然日）、6 个温柔评估时段（[10, 11, 15, 20, 21, 22] CST）、严格 72h 发卡冷却、24h 评估冷却（新强负面情绪可绕过评估冷却但绝不绕过 72h 发卡冷却）、未回应邀请 7 天自动过期解阻与暂停/同窗去重门禁。"
  - id: care_composer
    name: "低压关怀撰写员 (Low-Pressure Care Composer)"
    responsibility: "遵循宁缺毋滥原则，结合脱敏待办背景与个人风格指引（style_guidance）在疲惫/高压时生成 5–15 分钟超轻放松小邀请（invitation）或简短心里话（message），输出端 100% 拦截 UUID、强凭据、超长（>110 字）、重复卡片与说教/机器腔。"
---

# 低打扰主动关怀与防疲惫门禁蜂群技能（Proactive Low-Pressure Care SwarmSkill）

## 解决什么问题

主动触达型 Agent（情感陪伴、健康随访、学习督促、员工倦怠关怀）最容易翻车的三个问题：
1. **过度打扰**：刚写一条小事就疯狂弹推送，或未回应邀请长期卡死 / 冷却失控，造成通知疲惫；
2. **不合时宜**：深夜打扰、未提供独立总开关，或在对方刚点过「暂时不需要」后继续反复推送；
3. **机器腔、说教感与隐私外泄**：「根据您的情绪日志检测到您近期焦虑」，或把待办/笔记里的 UUID、密钥、银行卡号误带进卡片。

本 SwarmSkill 把主动关怀拆解为 **3 个协作角色**，完整可运行实现见 [scripts/proactive_care_swarm.py](scripts/proactive_care_swarm.py)，默认策略配置见 [references/gate_policy.json](references/gate_policy.json)，详细用法见 [README.md](README.md)。

## 三角色蜂群协作链路

1. **`signal_observer`（信号观察员）**：清洗近 14 天有效记录，按目标时区（默认 `Asia/Shanghai`）统计活跃天数与压力密度；单人陪伴场景支持传入脱敏未完成待办摘要（至多 5 条、每条 ≤60 字，剥离 UUID 与 S3 强凭据）与个人风格手册指引（`style_guidance`），并标记晚于 `last_evaluated_at` 的新强负面情绪。
2. **`gate_governor`（防疲惫门禁治理员）**：顺序评估独立 `care_enabled` 总开关、授权开关、最少条数与跨自然日数、6 个温柔评估时段（`[10, 11, 15, 20, 21, 22]` CST）、严格 72h 发卡冷却、24h 评估冷却（仅新强负面情绪可绕过评估冷却，72h 发卡冷却绝不绕过）、未回应邀请 7 天自动过期解阻（`invitation_expiry_days: 7`）、接收方暂停期与同窗防重。
3. **`care_composer`（低压关怀撰写员）**：仅在门禁全部放行且存在真实关怀信号时结合 `style_guidance` 生成简短自然文案（`invitation` 或 `message`），输出端 100% 拦截 UUID、S3 强凭据、内部字段名、控制字符、超长（>110 字）、重复卡片及反说教/机器腔禁用词。
