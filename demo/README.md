# 独立 Demo

这是使用浏览器本地数据的演示快照，拥有自己的 `index.html`、`src/main.tsx`、Provider、业务实现和样式。正式页面后续修改不会自动改变演示。

在仓库根目录执行 `npm run dev:demo` 或 `npm run build:demo`。产物位于 `demo/dist/`，与正式 `dist/` 分开。

依赖安装与静态资源共用仓库根目录的 `package.json` 和 `public/`；业务源码不互相导入。Demo 的 Vite 环境目录单独设置，不加载根目录 `.env.local`。本地客户端不创建云连接，云调用接口明确拒绝执行，AI、授权及共同记忆等需要真实服务的流程展示演示说明。

请在此目录维护演示需求，不要给正式应用重新加入 Demo 分支。若两个应用都需要更新某项表现，请分别修改并验证。
