# 知间 · 文档导航

更新：2026-12-11。本目录仅保留与当前线上运行架构（独立香港服务器 `zhijianapp.online` + 自建精简 Supabase + openJiuwen `agent-server` + Cloudflare CDN）严格一致的现行文档。

## 文档索引

| 主题 | 文档 | 说明 |
| --- | --- | --- |
| 项目入口与常用命令 | [项目 README](../README.md) | 本地开发、构建、测试与目录总览 |
| 系统架构与数据流 | [项目架构](architecture/README.md) | 前端、openJiuwen 智能体引擎、自建 Supabase、隐私边界与后台调度粒度 |
| 生产部署与运维手册 | [部署、域名与运维配置](operations/DEPLOYMENT_AND_OPS.md) | 香港服务器、SSH、域名/Cloudflare CDN、Caddy、SMTP 邮件模板、网络调优、备份与发版流程 |
| Android APK 打包 | [Android APK 指南](operations/ANDROID_APK.md) | Capacitor 8 打包、深链配置、Windows 构建注意事项与安装方法 |
| 智能体后端说明 | [agent-server README](../agent-server/README.md) | Python / openJiuwen 后端模块、本地启动与 Docker 部署 |
| 自建 Supabase 编排 | [supabase-selfhost README](../infra/supabase-selfhost/README.md) | 2C4G 精简 5 容器 Supabase 编排与备份脚本 |
| 前端样式与 Demo 规范 | [样式 README](../src/styles/README.md) · [Demo README](../demo/README.md) | 样式分层约定、独立 Demo 边界 |
| 离线评测基线 | [docs/evaluations](evaluations) | `npm run eval:p2` / `npm run eval:p4` 合成输入评测产物 |

## 维护约定

- **严禁写入明文密钥**：密码、API Key、SMTP 授权码、JWT Secret 仅保存在服务器 `.env` 或本机 `.env.local` 中，文档只记录变量名与存放路径。
- **链接检查**：修改或移动文档后执行 `npm run check:docs` 确保仓库内无断链。
