# PostgreSQL ACE 自进化策略库连接器 (`postgres-ace-playbook-connector`)

> **资产类型**：`mcp`（openJiuwen Agentic Hub 标准连接器） ｜ **版本**：`1.0.0`

## 解决什么问题

openJiuwen `ContextEvolver` (`ACEMemory`) 原生仅提供本地 `JSONFileConnector` 与 `MilvusConnector`，在容器化、多副本生产服务中无法直接共享持久化自进化策略库。

本连接器按 openJiuwen 标准 `stdio-mcp` 合约封装，开箱即用支持 **PostgreSQL (`postgresql://...`)**、**本地 SQLite (`sqlite:///...`)** 与 **内存测试 (`memory://`)** 三种后端，并提供 4 个标准 MCP 工具：

- `load_ace_playbook`：按工作区读取并排序活跃策略规则（自动初始化基线种子规则、屏蔽低分规则）
- `record_playbook_feedback`：记录 `helpful / not_helpful / not_now` 反馈计分并落库去重后的蒸馏新规则
- `prune_harmful_rules`：清理长期有害的非种子规则
- `export_playbook_snapshot`：导出零 PII 的规则分布审计摘要

## 凭证配置

在连接器凭证中配置 `ACE_PG_DSN`（如 `postgresql://user:pass@host:5432/dbname` 或 `sqlite:///./data/ace.db`），SQL 表结构见 [sql/schema.sql](sql/schema.sql)。

## 运行测试

```bash
pytest openjiuwen-assets/connectors/postgres-ace-playbook-connector/tests -v
```
