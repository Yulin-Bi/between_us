# `longitudinal-life-recap`

> **openJiuwen Agentic Hub 可复用技能（`package_type: "skill"`） ｜ 版本：`1.2.0`**
> 贡献团队：创意才是未来队（知间 / Between Us）

## 功能亮点

- **双轨记录门限（`evaluate_recap_gate`）**：满足「`>=4` 条且 `>=60` 字」**或**「`>=2` 条且 `>=180` 字」双轨放行，避免低频深记录被拒；
- **28 天 `skipped` 窗口顺延（`compute_rollover_start`）**：承接上一跳过窗口的未复盘记录，严格受 `max_days=28` 与授权起始时间 `processing_since` 双重钳制；
- **双视角分化与个人风格融入**：支持 `scope`（`memo` 行动/节奏回顾 vs `emotion` 心情/情感流动 vs `combined`）动态倾斜上下文预算，并支持安全脱敏后的 `style_guidance` 个人风格手册融入；
- **0.65 bigram 尾段语义去重（`assemble_recap_summary`）**：自动过滤与正文高度重叠的跨维度呼应与纵向趋势尾段，消除复述感；
- **零额外 LLM 的 L0/L1/L2 分层摘要与优雅降级装填**：保留更正子句（`更正/改为/取消`），结合 `openjiuwen.core.context_engine.TiktokenCounter` 在可控 Token 预算内优先压缩早期长记录而非硬截断；
- **源版本指纹缓存（`ProfileSummaryCache`）**：绑定 `{id, version}` 精确集合指纹，任意编辑、遗忘或撤权后立即失效；
- **可组合自进化规则**：支持注入由 `ACEMemory` 蒸馏的 `strategy_rules`，让复盘语气和行动建议随用户反馈持续进化。

## 运行单元测试

```bash
pytest openjiuwen-assets/skills/longitudinal-life-recap/tests/test_longitudinal_recap.py -v
```
