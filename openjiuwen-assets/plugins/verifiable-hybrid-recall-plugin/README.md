# 可追溯混合检索与记忆提炼插件 (`verifiable-hybrid-recall-plugin`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.1.0`

## 这个插件能帮你解决什么问题？

给 AI 加上长期记忆以后，用久了通常会遇到两类最让人头疼的体验问题：

1. **搜记忆不是漏查、串时间，就是同义词被精排切掉**：
   - 纯靠语义向量，搜“咖啡”“体检”“周五”这类短词容易漏查，向量服务抖动还会导致检索失效；
   - 问“我生日是哪天 / 我有哪些忌口”时，如果机械套用时间过滤会把长期偏好误杀；
   - 问“冰美式”命中了同义词“拿铁”，云端精排一旦按最高分比例硬截断，容易把有效的别名命中误删。
2. **长期记忆越记越乱、把别人习惯当本人、或拿旧记录盖新偏好**：
   - 模型有时把“同事小王爱喝冰美式”记到用户本人头上；
   - 工作日与周末两种并存习惯容易被粗暴覆盖，用户手动编辑过的记忆也可能被悄悄改写；
   - 编造原文不存在的摘录会不断污染后续对话。

本插件把「知间」生产链路中的中文时间窗解析、零内存 BM25 + 语义 + 精排混合检索器与保守冲突核验器封装为独立 openJiuwen 插件，让记忆检索**找得准、可观测**、记忆沉淀**每一条都查得到出处**。

## 插件里包含什么？

- **`tools/hybrid_recall_memory_tool.py`（`HybridRecallMemoryTool`）**：
  - `parse_query`：清洗复制聊天头与零宽字符，按北京时间（UTC+8）解析“昨天/上周/上个月/去年 X 月/最近 N 天/YYYY-MM-DD”等时间窗，并通过属性问法门控避免“生日/偏好/忌口”被误加时间过滤。
  - `expand_aliases`：清理标点、拆出最多 4 个同义词别名，并判断查询词是否需要走语义向量。
  - `rank_candidates`：融合零内存中文 Okapi BM25（保留否定词 `不/没/别/无`）、同义词匹配、可选语义余弦分（支持 `score_max` / `weighted_rrf` 两种融合模式）、跨编码器精排（`min_score=0.15` / `min_score_ratio=0.40` 且保护地板分之上的 `alias_hit` 命中）、同域近重复去重（绝不跨个人域/共享域合并，保护数字与否定词差异），并输出零 PII 的 `recall_trace` 诊断摘要。
  - `verify_memory_candidates`：逐条核对模型提炼出的候选记忆——
    - 每条必须附带 1–3 条**原文里一字不差的连续摘录**；
    - 内置**他人习惯防火墙**（拦截“同事/朋友/伴侣喜欢…”这类非本人习惯，同时放行“对方语气重时我会委屈”这类用户自身感受）；
    - 内置**4 类保守冲突分类链**（`temporal_correction` / `factual_conflict` / `both_valid_different_scope` / `complementary`），阻止更早的旧证据覆盖新记忆，并在旧记忆由用户手动编辑（`user_authored=True`）时附带显式警示，始终交由用户确认。
  - `format_public_sources`：把命中的参考记录整理成脱敏可读来源，不暴露底层数据库 UUID。
- **`rails/evidence_grounding_rail.py`（`EvidenceGroundingRail`）**：
  - 在 `before_model_call` 注入极简的“只记本人稳定偏好、必须给原文摘录、冲突分类交用户确认”规则，卸载时干净移除。
  - 在 `after_tool_call` 自动过滤无原文摘录、他人习惯、缺少冲突目标或被标记为过期覆盖（`block_stale`）的候选记忆。

## 适用场景

- 个人知识库、随记、长期陪伴型 AI 助手
- 客服工单历史检索与用户画像沉淀
- 投研纪要、随访记录等要求“每条结论可回溯原文”的业务 Agent

## 运行测试

```bash
pytest openjiuwen-assets/plugins/verifiable-hybrid-recall-plugin/tests -v
```
