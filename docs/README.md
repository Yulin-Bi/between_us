# 知间 · 文档导航

2026-12-20 核对。正式站由香港 Caddy 提供 HTTPS 和静态文件，Cloudflare 仅提供 DNS。自建 Supabase 负责认证、数据与实时推送，`agent-server` 负责业务接口和后台任务。

新会话从[协作约定](../AGENTS.md)和[交接指南](PROJECT_HANDOVER.md)开始。另有[阶段历史](OPTIMIZATION_HISTORY.md)、[回归清单](REGRESSION_TESTS.md)和[后续工作](ROADMAP.md)。

## 文档索引

| 主题 | 文档 | 说明 |
| --- | --- | --- |
| 项目入口与常用命令 | [项目 README](../README.md) | 本地开发、构建、测试与目录总览 |
| 系统架构与数据流 | [项目架构](architecture/README.md) | 前端、openJiuwen 智能体引擎、自建 Supabase、隐私边界与后台调度粒度 |
| 大模型 API 与向量记忆审计 | [API 与向量记忆深度审计](architecture/API_AND_VECTOR_MEMORY_AUDIT.md) | 全链路大模型/向量调用粒度、提示词与上下文审查，以及分阶段整改追踪清单 |
| 大模型自主决策与护栏治理 | [自主决策与过度防御审计](architecture/LLM_AUTONOMY_AND_GUARDRAIL_AUDIT.md) · [核心卖点评测集 V2](evaluations/PRODUCT_CORE_EVAL_V2.md) | 程序与模型职责边界、六阶段治理方案、精选 325 题评测集与模拟模型验收 |
| 全项目四维审计与旧兼容清理 | [全项目四维审计与清理报告](architecture/FULL_PROJECT_AUDIT_AND_LEGACY_CLEANUP.md) · [分功能评测集索引](../agent-server/evals/features/manifest.json) | 覆盖前后端、AI 引擎、后台任务与 178 份迁移的功能设计、API 评测集、过度防御与旧兼容清理路线 |
| 生产部署与运维手册 | [部署、域名与运维配置](operations/DEPLOYMENT_AND_OPS.md) | 域名直连、Caddy、邮件、备份恢复、发版顺序与验收 |
| Android APK 打包 | [Android APK 指南](operations/ANDROID_APK.md) | Capacitor 8 打包、深链配置、Windows 构建注意事项与安装方法 |
| iOS 无 Mac 打包（SideStore） | [iOS SideStore 指南](operations/IOS_SIDESTORE.md) | GitHub Actions `macos-15` 云端构建无签名 `.ipa`、SideStore 订阅源与自动续签 |
| 智能体后端说明 | [agent-server README](../agent-server/README.md) | Python / openJiuwen 后端模块、本地启动与 Docker 部署 |
| 自建 Supabase 编排 | [supabase-selfhost README](../infra/supabase-selfhost/README.md) | 五个容器的分工、备份策略与恢复演练 |
| 数据库变更与验证 | [现行结构](architecture/README.md#数据库结构与迁移) · [迁移目录](../supabase/migrations) · [测试说明](../supabase/tests/README.md) | 核对迁移编号、数据归属、权限和并发测试 |
| 前端样式与 Demo 规范 | [样式 README](../src/styles/README.md) · [Demo README](../demo1/README.md) | 样式分层约定、独立原型边界 |
| 历史资料 | [离线评测基线](evaluations) · [101 版发布清单](operations/RELEASE_101.json) | 评测文件保留原始结果。清单只对应 101 版，不能用作新版镜像或 APK 的校验依据 |

## 维护约定

- 变更域名、部署过程、迁移或测试入口时，同步核对对应手册。发布清单按版本保留，阶段审查原稿在项目外归档。未完成的验证项写进相应验收步骤。
- 文档只记录敏感变量名与配置路径。密钥、口令和授权码保存在对应环境。
- 执行 `npm run check:docs` 检查默认范围。该命令不会验证示例命令、外部链接或线上状态。若需复查全部 Markdown，在仓库根目录执行下列 PowerShell 命令。

```powershell
$files = @(git -c core.quotepath=false ls-files -co --exclude-standard -- '*.md' | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
node scripts/check-docs.mjs @files
```
