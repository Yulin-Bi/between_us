# 知间 openJiuwen Agent Server

基于 [openJiuwen (`agent-core`)](https://github.com/openJiuwen-ai/agent-core) 构建的 Python 后端智能体服务，与现有 React 前端及 Supabase（Auth / PostgreSQL / RLS 隐私授权账本）协同工作。

## 核心 openJiuwen 集成模块

- **LLM 与结构化输出**（`app/llm.py`）：基于 `openjiuwen.core.foundation.llm.Model`、`ProviderType`、`JsonOutputParser` 与 `OpenAIEmbedding`。
- **双域隐私记忆与混合检索**（`app/memory/`）：基于 `openjiuwen.core.memory.LongTermMemory` + `MemUpdateChecker` + 自定义 `PGVectorBaseVectorStore`（桥接 Supabase PostgreSQL `pgvector` HNSW 索引），叠加指数时间衰减与双域隔离（`personal:{user_id}` / `shared:{relationship_id}`）。
- **隐私防火墙护栏**（`app/rails/privacy_firewall.py`）：标准 `openjiuwen.core.single_agent.rail.AgentRail`，修复原 `privacy-filter.ts` 原文泄漏检测失效与数字/引号误杀问题。
- **私人陪伴助手**（`app/agents/personal_assistant.py`）：基于 `openjiuwen.core.single_agent.ReActAgent` + `ContextEngine`（`DialogueCompressor` + `TiktokenCounter`）+ 4 个受 RLS 保护的只读/草案工具。
- **客观第三方调解专家**（`app/agents/neutral_mediator.py`）：基于 `openjiuwen.core.workflow.Workflow`（`Start -> Sanitize -> NeutralMediate -> End`），单客观第三方一次性权衡并执行零原文泄露审计，不引入多 Agent 对峙循环。

## 本地开发启动

1. 在 Supabase SQL Editor 执行 [supabase/setup/memory-pgvector.sql](../supabase/setup/memory-pgvector.sql)（仅首次启用 `pgvector` 时需要）。
2. 复制环境变量并填写配置：

```powershell
Copy-Item agent-server\.env.example agent-server\.env
```

3. 使用 Python 3.12 虚拟环境启动（Windows 下若项目位于 OneDrive，建议将 venv 放在 `%LOCALAPPDATA%\zhijian-agent-venv`）：

```powershell
uvicorn app.main:app --app-dir agent-server --host 127.0.0.1 --port 8000 --reload
```

4. 前端 `.env.local` 中设置 `VITE_AGENT_SERVER_URL=http://127.0.0.1:8000` 即可把「私人助手」与「一起决定」接入本服务（未设置时自动回退至原有 Supabase Edge Functions）。

## Docker 一键部署（适用于评委体验或香港轻量服务器）

```sh
cd agent-server
cp .env.example .env
docker compose up -d --build
curl http://127.0.0.1:8000/health
```
