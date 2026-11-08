# 知间（between us）

面向个人记录与双人关系空间的应用，包含个人备忘、情绪海、心意卡、共同约定、协商、私人助手、记忆与关系建议。

正式前端使用 React 19、TypeScript、Vite 7；后端使用 Supabase Auth、PostgreSQL/RLS 和 Edge Functions；Android 通过 Capacitor 8 打包正式网页产物。Demo 是独立的本地演示应用。

完整说明见[项目架构](docs/architecture/README.md)，方案、操作指南和历史验证统一从[文档导航](docs/README.md)进入。本文与架构说明依据 2026-11-04 工作区源码维护，不代表云端部署状态。

## 快速开始

在仓库根目录安装依赖：

```sh
npm ci
npm run dev:demo     # 本地演示，不连接正式后端
```

开发正式应用时，将 [.env.example](.env.example) 复制为 `.env.local`，填写 `VITE_SUPABASE_URL` 和 `VITE_SUPABASE_PUBLISHABLE_KEY`，然后运行：

```sh
npm run dev          # 正式应用，读取根目录环境文件
```

正式应用缺少配置时会提示配置问题，不会切换成演示数据。模型凭据、service role 和 worker 密钥只配置在服务端，不能放进前端的 `VITE_` 变量。

## 目录与维护入口

| 目录 | 职责 |
| --- | --- |
| [src/app](src/app) | 正式应用路由、登录状态与 Provider |
| [src/features](src/features) | 按业务组织的页面、组件、服务与类型 |
| [src/components](src/components) / [src/lib](src/lib) | 公共 UI、页面基础组件、客户端与工具 |
| [src/styles](src/styles/README.md) | 正式样式入口与按职责划分的模块 |
| [demo](demo/README.md) | 独立演示入口、业务数据、页面和样式 |
| [public](public) | 两个应用共用的静态图片等资源 |
| [supabase/functions](supabase/functions) | 业务 API、模型调用与后台 worker |
| [supabase/migrations](supabase/migrations) | 数据库结构、RLS、受检 RPC 与演进历史 |
| [supabase/setup](supabase/setup) / [supabase/seed](supabase/seed/README.md) | 调度安装 SQL / 按需手动测试数据 |
| [src/test](src/test) / [tests](tests) / [scripts](scripts) | 单元与数据库测试、浏览器用例及验证脚本 |
| [docs](docs/README.md) | 架构、方案、实施记录、报告和评测数据 |

正式开发修改 `src/`，演示开发修改 `demo/src/`。两者共享依赖安装、`public/` 静态资源与 `src/styles` 样式模块（Demo 只额外保留 `demo/src/styles/demo.css` 做演示提示条）；业务源码不互相导入，构建会拒绝正式包引用 Demo，以及 Demo 引用正式源码或打包 Supabase SDK。正式页面没有 Demo 模式分支，也没有 `cloud.tsx` 双入口。演示的独立副本位于 `../zhijian-promo`，用于宣传页示意。

## 构建与验证

```sh
npm run build       # 正式产物：dist/
npm run build:demo  # 演示产物：demo/dist/
npm run check       # 正式类型、lint、文档链接、Vitest、生产构建
npm run check:docs  # Markdown 本地文件链接检查
npm run test:e2e    # 独立 Demo 浏览器交互
npm run test:styles # 正式页面截图和计算样式回归
npx playwright test --config tests/playwright.memory.config.ts # 正式记忆 UI，拦截后端响应
```

服务端另有 `npm run check:edge`、`npm run test:edge`，真实 PostgreSQL 并发检查使用 `npm run test:p0:postgres`、`test:p2:postgres`、`test:p3:postgres` 和 `test:p4:postgres`。浏览器模拟、嵌入式数据库测试、真实数据库并发与云端验收的边界见[测试索引](docs/architecture/README.md#测试与验证边界)。

Android 使用 `npm run android:apk` 或 `npm run android:apk:release`，均先构建正式前端；配置与打包说明见 [Android 指南](docs/operations/ANDROID_APK.md)。

离线评测使用 `npm run eval:p2` 和 `npm run eval:p4`，默认只处理合成输入，不调用模型，输出到 [docs/evaluations](docs/evaluations)。真实模型模式需要显式启用，详见 [P4 记录](docs/implementation/P4_实施与验收记录_2026-10-29.md)。

文档统一放在 `docs/`。历史报告保留原日期、验证范围与发布结论；当前架构和开发入口以本文及[架构 README](docs/architecture/README.md)为准。
