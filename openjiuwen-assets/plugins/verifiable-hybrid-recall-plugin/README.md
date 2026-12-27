# 可追溯混合检索与记忆提炼插件 (`verifiable-hybrid-recall-plugin`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.2.0`

## 这个插件能帮你解决什么问题？

给 AI 加上长期记忆以后，用久了通常会遇到两类最让人头疼的体验问题：

1. **搜记忆不是漏查、串时间，就是高置信度次高记忆被精排或去重误切**：
   - 纯靠语义向量，搜“咖啡”“体检”“周五”这类短词容易漏查，向量服务抖动还会导致检索失效；
   - 问“我生日是哪天 / 我有哪些忌口”时，机械套用时间过滤会误杀长期偏好；问“我去年12月有什么记忆？”这类纯时间泛问句时，剥掉时间词后又容易搜不出任何结果；
   - 记忆正文里常包含多处日期提及，相对日期（如“去年12月”）必须锚定记忆自身的 `updated_at` 而不是当前年份；
   - 首条精排分数高达 `0.95` 时，按相对比例硬截断容易误杀 `0.30` 左右的高置信度次高相关记忆或别名命中；遗忘/清理检索场景下普通去重还会合并掉不同 `mem_id` 的待忘条目。
2. **长期记忆越记越乱、误贴临床标签、或把只读聊天记忆当成冲突替换目标**：
   - 模型有时把“同事小王爱喝冰美式”记到用户本人头上，或给日常情绪贴上“抑郁症/焦虑型依恋”等临床病理诊断标签；
   - 工作日与周末两种并存习惯容易因“最近/现在”等日常副词被误判为覆盖替换，只读聊天记忆（`read_only=True`）也不应被离线提炼误标为冲突替换目标；
   - 编造原文不存在的摘录会不断污染后续对话。

本插件把「知间」生产链路中的中文多日期时间窗解析、零内存 BM25 + 语义 + 精排混合检索器与保守冲突核验器封装为独立 openJiuwen 插件，让记忆检索**找得准、可观测**、记忆沉淀**每一条都查得到出处**。

## 插件里包含什么？

- **`tools/hybrid_recall_memory_tool.py`（`HybridRecallMemoryTool`）**：
  - `parse_query`：清洗复制聊天头与零宽字符，按北京时间（UTC+8）解析“昨天/上周/上个月/去年 X 月/最近 N 天/YYYY-MM-DD/M月D日”等时间窗，通过属性问法门控保护长期属性，并对“我去年12月有什么记忆？”等纯时间泛问句保留 `time_stripped=False` 兜底标记。
  - `extract_time_windows`（`extract_content_time_windows`）：基于 `finditer` 收集正文中的全部多处日期提及，并支持通过 `reference_time` 锚定记忆自身的 `updated_at`。
  - `expand_aliases`：清理标点、拆出最多 4 个同义词别名，并判断查询词是否需要走语义向量。
  - `rank_candidates`：融合零内存中文 Okapi BM25（保留否定词 `不/没/别/无`）、同义词匹配、可选语义余弦分（支持 `score_max` / `weighted_rrf`）、纯时间泛问句时间窗兜底召回、跨编码器精排（`min_score=0.15` / `min_score_ratio=0.40` / `ratio_protect_score=0.28`，同时保护高置信度次高相关与 `alias_hit` 命中）、同域近重复去重（`deduplicate_near_duplicates`，绝不跨个人域/共享域合并，遗忘场景 `preserve_chat_refs=True` 保留全部独立 `mem_id`），并输出零 PII 的 `recall_trace` 诊断摘要。
  - `verify_memory_candidates`：逐条核对模型提炼出的候选记忆——
    - 每条必须附带 1–3 条**原文里一字不差的连续摘录**；
    - 支持 `existing_memories` 中标有 `read_only=True` 的只读聊天记忆（仅做 `redundant` 防重，严禁作为 `conflicting` 替换目标）；
    - 内置**他人习惯防火墙**与**临床病理诊断标签单条前置过滤**（`is_pathological_diagnosis_label`，单条拦截不连坐整批，放行“轻微胃炎/心理学播客”等日常健康与兴趣记录）；
    - 内置**4 类保守冲突分类链**（`temporal_correction` / `factual_conflict` / `both_valid_different_scope` / `complementary`），`_EXPLICIT_CHANGE_RE` 剔除宽泛裸副词“最近/现在”，避免场景并存习惯被误判覆盖；阻止更早旧证据覆盖新记忆，并在 `user_authored=True` 时附带显式警示，始终交由用户确认。
  - `format_public_sources`：把命中的参考记录整理成脱敏可读来源，不暴露底层数据库 UUID。
- **`rails/evidence_grounding_rail.py`（`EvidenceGroundingRail`）**：
  - 在 `before_model_call` 注入极简的“只记本人稳定偏好、不做病理诊断、只读记忆仅防重、必须给原文摘录、冲突交用户确认”规则，卸载时干净移除。
  - 在 `after_tool_call` 自动单条过滤无原文摘录、他人习惯、临床病理标签、缺少冲突目标或被标记为过期覆盖（`block_stale`）的候选记忆。

## 适用场景

- 个人知识库、随记、长期陪伴型 AI 助手
- 客服工单历史检索与用户画像沉淀
- 投研纪要、随访记录等要求“每条结论可回溯原文”的业务 Agent

## 运行测试

```bash
pytest openjiuwen-assets/plugins/verifiable-hybrid-recall-plugin/tests -v
```
