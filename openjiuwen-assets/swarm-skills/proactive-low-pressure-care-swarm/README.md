# 低打扰主动关怀与防疲惫门禁蜂群技能 (`proactive-low-pressure-care-swarm`)

> **资产类型**：`SwarmSkill`（`kind: team-skill`） ｜ **版本**：`1.1.0`

## 三角色职责

1. `signal_observer`：聚合近 14 天有效情绪/待办信号，支持单人陪伴脱敏待办摘要（至多 5 条、每条 ≤60 字，剥离 UUID/强凭据）与个人风格指引（`style_guidance`），并识别晚于上次评估的新强负面情绪。
2. `gate_governor`：严格执行独立 `care_enabled` 总开关、授权门禁、≥3 条且跨 ≥2 天门槛、6 个温柔评估时段（`[10, 11, 15, 20, 21, 22]` CST）、严格 72h 发卡冷却、24h 评估冷却（新强负面情绪可绕过 24h 评估冷却但绝不绕过 72h 发卡冷却）、未回应邀请 7 天自动过期解阻（`invitation_expiry_days: 7`）、接收方暂停期与同窗防重门禁。
3. `care_composer`：宁缺毋滥，常态静默；高压/疲惫时结合 `style_guidance` 输出 5–15 分钟零压力小邀请或温暖心里话，输出端 100% 拦截 UUID、强凭据、超长（>110 字）、重复卡片与反说教/机器腔词。

## 运行测试

```bash
pytest openjiuwen-assets/swarm-skills/proactive-low-pressure-care-swarm/tests -v
```
