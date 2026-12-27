# 知间（between us）

面向个人记录与双人关系空间的应用，包含个人备忘、情绪海、心意卡、共同约定、一起决定（协商）、私人助手、长期记忆与关系建议。

- **线上网页版（电脑 / 手机浏览器免安装）**：[zhijianapp.online](https://zhijianapp.online)。Cloudflare 仅提供 DNS 解析，浏览器直连香港 Caddy，`www` 跳转到主域名。
- **Android 客户端安装体验（APK 直链）**：[zhijian-android.apk](https://zhijianapp.online/downloads/zhijian-android.apk)（与网页版账号、长期记忆及双人空间实时互通；网页版「我的 → 知间通知」最新公告中同样提供下载入口）。
- **后端架构**：香港轻量服务器完全自建部署 — Python 3.12 + `openjiuwen==0.1.22` 智能体后端（`api.zhijianapp.online`）+ 精简 5 容器自建 Supabase / PostgreSQL 17 + `pgvector`（`db.zhijianapp.online`）+ Caddy 自动 HTTPS。
- **客户端**：React 19 + TypeScript + Vite 7（代码拆包与路由懒加载）+ Capacitor 8 Android APK。
- **独立演示**：`demo1/` 是完全隔离的本地交互原型，不连接正式后端。

查看[系统架构与数据流](docs/architecture/README.md)、[部署与运维手册](docs/operations/DEPLOYMENT_AND_OPS.md)或[文档导航](docs/README.md)。

换账号或新会话接手时，先读[协作约定](AGENTS.md)与[项目交接指南](docs/PROJECT_HANDOVER.md)，再查[回归清单](docs/REGRESSION_TESTS.md)和[后续工作](docs/ROADMAP.md)。

## 快速开始

在仓库根目录安装依赖：

```sh
npm ci
npm run dev:demo     # 本地演示，不连接正式后端
```

开发正式应用时，将 [.env.example](.env.example) 复制为 `.env.local`，填写 `VITE_SUPABASE_URL`、`VITE_SUPABASE_PUBLISHABLE_KEY`、`VITE_AGENT_SERVER_URL` 和 `VITE_PUBLIC_WEB_URL`。正式构建会校验这四项。

```sh
npm run dev          # 正式应用，读取根目录环境文件
```

正式应用缺少配置时会明确提示，不会回退到演示数据。大模型 API Key、service role 与数据库密码只配置在服务端，严禁放进前端 `VITE_` 变量。

## 目录与维护入口

| 目录 | 职责 |
| --- | --- |
| [src/app](src/app) | 正式应用路由（含次级路由懒加载）、登录状态与 Provider |
| [src/features](src/features) | 按业务组织的页面、组件、服务与单测 |
| [src/components](src/components) / [src/lib](src/lib) | 公共 UI、通用日历弹窗、客户端与工具 |
| [src/styles](src/styles/README.md) | 正式样式入口与按职责划分的模块 |
| [agent-server](agent-server/README.md) | Python / openJiuwen 智能体引擎、业务 API 与后台自治调度器 |
| [infra/supabase-selfhost](infra/supabase-selfhost/README.md) | 2C4G 精简自建 Supabase Docker 编排、备份脚本与 6 位 OTP 邮件模板 |
| [supabase/migrations](supabase/migrations) | 数据库结构、RLS 和 RPC 迁移，按文件名顺序应用。见[现行数据结构](docs/architecture/README.md#数据库结构与迁移)与[数据库测试](supabase/tests/README.md) |
| [demo1](demo1/README.md) | 独立交互原型入口、业务数据、页面和样式 |
| [openjiuwen-assets](openjiuwen-assets/README.md) | openJiuwen 11 项全类型社区资产包（覆盖 Agentic Hub 全部 6 类资产：插件 / 专家模板 / 技能 / 专家团 / MCP 连接器 / SwarmSkill）与上游 PR 说明 |
| [docs](docs/README.md) | 现行架构、部署运维与 Android 打包文档 |

正式开发修改 `src/`，原型展示修改 `demo1/src/`。构建期与单测强制保证正式包不引入 Demo，Demo 不引入正式源码或 Supabase SDK。

## 构建与验证

```sh
npm run build       # 正式前端构建：dist/
npm run build:demo  # 原型前端构建：demo1/dist/
npm run check       # typecheck + lint + check:docs + vitest + 生产构建
npm run check:docs  # Markdown 本地文件链接检查
npm run test:e2e    # 独立 Demo 浏览器交互测试
npm run test:styles # 正式前端使用模拟响应的截图与样式回归
npm run test:p4:postgres # 仅在隔离 PostgreSQL 容器运行完整迁移与并发回归
```

后端 `agent-server` 测试（Windows 下 venv 位于 `%LOCALAPPDATA%\zhijian-agent-venv`）：

```powershell
& "$env:LOCALAPPDATA\zhijian-agent-venv\Scripts\pytest.exe" agent-server/tests -v
```

Android 打包使用 `npm run android:apk` 或 `npm run android:apk:release`。网页更新后，已安装的 APK 仍使用打包时的静态文件，分发前按 [Android 指南](docs/operations/ANDROID_APK.md)重建并验收。
