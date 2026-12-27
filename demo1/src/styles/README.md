# Demo 样式维护

[Demo 入口](../main.tsx)加载本地的 `index.css`、`foundation/fonts.css`、`demo.css`、`demo-promo.css` 和 `demo1-art.css`。信纸字体在 Demo 静态引入，正式客户端按需加载。

- Demo 提示条和演示排版分别维护在 [demo.css](demo.css) 和 [demo-promo.css](demo-promo.css)。
- 共享主题在[正式样式目录](../../../src/styles/README.md)维护。修改后从仓库根目录运行 `npm run sync:styles`。[同步脚本](../../../scripts/sync-demo-styles.mjs)覆盖 `demo1-art.css` 和 `theme/*.css`，移除正式目录中已不存在的主题分片。其他样式文件独立维护。
- 用[样式同步测试](../../../src/test/style-sync.test.ts)检查副本一致性，执行 `npm run build:demo` 和 `npm run test:e2e` 验证 Demo。正式前端的截图回归见[样式测试](../../../tests/e2e-styles/README.md)。
