# PostgreSQL ACE 自进化策略库连接器 (`postgres-ace-playbook-connector`)

> **资产类型**：`mcp`（openJiuwen Agentic Hub 标准连接器） ｜ **版本**：`1.2.0`

## 解决什么问题

openJiuwen `ContextEvolver` (`ACEMemory`) 原生仅提供本地 `JSONFileConnector` 与 `MilvusConnector`，在容器化、多副本生产服务中无法直接共享持久化自进化策略库；同时，简单线性加减分容易在冷启动阶段被 1～2 次偶发点击剧烈拉偏。

本连接器按 openJiuwen 标准 `stdio-mcp` 合约封装，开箱即用支持 **PostgreSQL (`postgresql://...`)**、**本地 SQLite (`sqlite:///...`)** 与 **内存测试 (`memory://`)** 三种后端，内置 **贝叶斯先验平滑效用引擎（`k=2.0`）+ 30 天指数新鲜度衰减（`0.7 * validity + 0.3 * freshness`）+ 7 天归因去重与隔离期探索名额**，提供 **5 个标准 MCP 工具** 及个人互动风格手册格式化工具：

- `load_ace_playbook`：按工作区读取并按贝叶斯效用与新鲜度排序活跃策略规则（自动初始化基线种子规则、为 7 天隔离期规则保留可控探索名额、屏蔽低分规则）
- `record_playbook_feedback`：按证据等级记录 `helpful / not_helpful / not_now` 反馈（支持 7 天防抖去重）并落库去重后的蒸馏新规则
- `prune_harmful_rules`：清理长期有害的非种子规则
- `delete_playbook_rule`：严格按 `(workspace_id, rule_id)` 作用域单条精准删除规则并返回 `{"deleted": bool}`，严禁跨工作区删除
- `export_playbook_snapshot`：导出零 PII 的规则分布与分区基线审计摘要
- `format_personal_style_guidance(rows, max_rules=4, max_chars=80)` 与 `PersonalStylePlaybook`：支持 `verbosity` / `empathy_ratio` / `recap_tone` / `proactive_timing` 4 维闭集个人风格效用排序，按贝叶斯效用选出每维最优表达指引，自动过滤低效用/UUID/内部标识/强凭据，零内部 ID 外泄

## 凭证配置

在连接器凭证中配置 `ACE_PG_DSN`（如 `postgresql://user:pass@host:5432/dbname` 或 `sqlite:///./data/ace.db`），SQL 表结构见 [sql/schema.sql](sql/schema.sql)。

## 运行测试

```bash
pytest openjiuwen-assets/connectors/postgres-ace-playbook-connector/tests -v
```
