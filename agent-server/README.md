# 知间 openJiuwen Agent Server

基于 [openJiuwen (`agent-core==0.1.22`)](https://github.com/openJiuwen-ai/agent-core) 构建的 Python 3.12 后端服务，已完全承接知间的全部智能体引擎、业务接口与后台自治任务，线上部署于 `https://api.zhijianapp.online`（Docker 内网直连自建 Supabase `zhijian-sb-kong` 与 `zhijian-sb-db`）。

## 核心模块

- **LLM 与 Embedding**（[app/llm.py](app/llm.py)）：基于 `openjiuwen.core.foundation.llm.Model`（默认 `deepseek-flash`）与 `OpenAIEmbedding`（SiliconFlow `BAAI/bge-m3`，1024 维）。
- **双域隐私记忆与混合检索**（[app/memory/](app/memory)）：`openjiuwen.core.memory.LongTermMemory` + `MemUpdateChecker` + `PGVectorBaseVectorStore`（PostgreSQL `pgvector` HNSW 索引），严格隔离 `personal:{user_id}` 与 `shared:{relationship_id}`。
- **隐私防火墙护栏**（[app/rails/privacy_firewall.py](app/rails/privacy_firewall.py)）：标准 `openjiuwen.core.single_agent.rail.AgentRail`，防止跨成员原文泄露。
- **私人陪伴助手**（[app/agents/personal_assistant.py](app/agents/personal_assistant.py)）：`ReActAgent` + `ContextEngine`（`DialogueCompressor` + `TiktokenCounter`）+ 按需记忆召回工具 `recall_my_memories`（仅主动调用时前端展示「已参考记忆」徽章）。
- **客观第三方调解专家**（[app/agents/neutral_mediator.py](app/agents/neutral_mediator.py)）：`openjiuwen.core.workflow.Workflow`（`Start -> Sanitize -> NeutralMediate -> End`），零原文泄露审计。
- **后台自治调度器**（[app/workers/background.py](app/workers/background.py)）：统一执行跨来源记忆提炼（72h + 北京夜间谷价窗口 + 最小新动态门禁）、增量 `pgvector` 向量同步、周期生活/情绪回顾、自进化关系建议、Mango 主动关怀（11:00/20:00 窗口 + 72h 冷却）以及 7 天冷静期到期账号注销清理。
- **全量业务路由**（[app/main.py](app/main.py)）：`/v1/personal-agent`、`/v1/negotiation`、`/v1/relationships`、`/v1/wish-cards`、`/v1/advice/*`、`/v1/workers/run`、`/health`，完全替代原 Supabase Edge Functions。

## 本地开发与测试

1. 复制环境变量模板并填写本地/测试凭据（切勿提交 `.env`）：

```powershell
Copy-Item agent-server\.env.example agent-server\.env
```

2. 使用 Python 3.12 虚拟环境启动（Windows 下建议将 venv 放在 `%LOCALAPPDATA%\zhijian-agent-venv`，避开 OneDrive 同步锁）：

```powershell
& "$env:LOCALAPPDATA\zhijian-agent-venv\Scripts\uvicorn.exe" app.main:app --app-dir agent-server --host 127.0.0.1 --port 8000 --reload
```

3. 运行单元测试：

```powershell
& "$env:LOCALAPPDATA\zhijian-agent-venv\Scripts\pytest.exe" agent-server/tests -v
```

## 生产 Docker 部署

生产使用 [docker-compose.prod.yml](docker-compose.prod.yml) 和 [Caddyfile](Caddyfile)。生产切换使用已验证的镜像 ID，详见 [生产部署与运维手册](../docs/operations/DEPLOYMENT_AND_OPS.md)。开发环境使用独立的 `.env.development`、开发项目和本机端口 8001。

```sh
cd agent-server
bash scripts/deploy-verified.sh "$VERIFIED_IMAGE_ID"
curl https://api.zhijianapp.online/health
```
