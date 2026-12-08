# `longitudinal-life-recap`

> **openJiuwen Agentic Hub 可复用技能（`package_type: "skill"`）**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 功能亮点

- **跨维度关联分析**：联合阅读结构化备忘/任务记录与情绪笔记，定位生活节奏与情绪波动之间的真实联系；
- **Token 感知分层预算**：使用 `openjiuwen.core.context_engine.TiktokenCounter` 替代脆弱的字符硬截断，确保在可控预算内均衡保留近期事件、情绪和多期历史；
- **多周期纵向轨迹**：自动引入最多 4 期历史复盘，输出 `longitudinal_trend` 与 `cross_domain_connections`；
- **可组合自进化规则**：支持注入由 `ACEMemory` 蒸馏的 `strategy_rules`，让复盘语气和行动建议随用户反馈持续进化。

## 运行单元测试

```bash
pytest tests/test_longitudinal_recap.py -v
```
