# 低打扰主动关怀与防疲惫门禁蜂群技能 (`proactive-low-pressure-care-swarm`)

> **资产类型**：`SwarmSkill`（`kind: team-skill`） ｜ **版本**：`1.0.0`

## 三角色职责

1. `signal_observer`：聚合近 14 天有效情绪/待办信号，过滤删除项并抽象为负荷指标。
2. `gate_governor`：严格执行 ≥3 条、跨 ≥2 天、每日发送窗口、48h 冷却期、接收方暂停期与同窗防重门禁。
3. `care_composer`：宁缺毋滥，常态静默；高压/疲惫时输出 5–15 分钟零压力小邀请，并通过反说教/防归因审计。

## 运行测试

```bash
pytest openjiuwen-assets/swarm-skills/proactive-low-pressure-care-swarm/tests -v
```
