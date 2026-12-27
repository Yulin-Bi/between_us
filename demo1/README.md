# 独立原型 Demo（demo1）

`demo1/` 是使用浏览器本地数据的独立交互原型，拥有自己的 `index.html`、`src/main.tsx`、Provider、业务数据与整套视觉样式，完全不连接正式后端。

## 启动与构建

在仓库根目录执行：

```sh
npm run dev:demo    # 启动原型开发预览（http://127.0.0.1:5175）
npm run build:demo  # 类型检查并构建独立产物：demo1/dist/
```

（`npm run dev:demo1` 与 `npm run build:demo1` 保持为等效别名。）

## 边界说明

- 依赖安装与公共静态资源共用仓库根目录的 `package.json` 和 `public/`；业务源码与正式应用 `src/` 完全隔离，互不导入。
- `demo1/vite.config.ts` 与根目录 `vite.config.ts` 在构建期双向校验边界：正式包禁止引入 `demo1/`，原型包禁止引入 `src/` 或 `@supabase/*`。
- 原型环境目录单独设置，不读取根目录 `.env.local`。本地客户端不建立云连接，AI、漂流海与共同记忆等模块均由本地演示数据驱动。
