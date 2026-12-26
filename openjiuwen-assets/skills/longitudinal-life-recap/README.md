# `longitudinal-life-recap`

> **openJiuwen Agentic Hub 可复用技能（`package_type: "skill"`） ｜ 版本：`1.1.0`**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 功能亮点

- **跨维度关联分析**：联合阅读结构化备忘/任务记录与情绪笔记，定位生活节奏与情绪波动之间的真实联系；
- **零额外 LLM 的 L0/L1/L2 分层摘要**：对长周期记录自动构造 L0 主题句与 L1 保留更正子句（`更正/改为/取消`）的抽取式摘要；
- **`L2 → L1 → L0` 优雅降级装填**：结合 `openjiuwen.core.context_engine.TiktokenCounter` 在可控 Token 预算内优先压缩早期长记录而非硬截断，突破固定期数与条数上限；
- **源版本指纹缓存（`ProfileSummaryCache`）**：绑定 `{id, version}` 精确集合指纹，任意编辑、遗忘或撤权后立即失效；
- **可组合自进化规则**：支持注入由 `ACEMemory` 蒸馏的 `strategy_rules`，让复盘语气和行动建议随用户反馈持续进化。

## 运行单元测试

```bash
pytest openjiuwen-assets/skills/longitudinal-life-recap/tests/test_longitudinal_recap.py -v
```
