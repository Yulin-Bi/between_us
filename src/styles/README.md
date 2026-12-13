# 正式样式维护

`src/main.tsx` 只导入 `index.css`。样式按职责维护，不再增加 v15/v17/v18、polish 等按历史版本叠加的文件。

- `foundation/tokens.css`：颜色、字号、间距等语义变量。
- `foundation/base.css`：全局排版、页面框架、基础元素与响应式规则。
- `foundation/fonts.css`：字体声明及信纸字体；相对字体路径以此文件为基准。
- `components/brand.css`：品牌、插画、页面基础组件。
- `components/controls.css`：跨页面的表单和控件。
- `features/*.css`：对应业务的布局与组件，直接修改所属文件。
- `demo1-art.css` 与 `theme/*.css`：统一纸本画册与动态主题样式，按业务模块拆分在 `theme/01-*.css`～`theme/09-*.css`；修改后运行 `npm run sync:styles` 自动同步至 `demo1/src/styles/`（由 `src/test/style-sync.test.ts` 校验不漂移）。

入口先加载基础样式和共享组件，再加载需要覆盖共享控件的业务规则。调整顺序会影响同等优先级的选择器，应连同具体页面验证。不要为修复局部问题在入口末尾新增全站覆盖文件。

样式回归测试 `npm run test:styles` 的本地基准默认保存在 `.gitignore` 忽略的 `tests/e2e-styles/snapshots/` 中，大范围重构前按需通过 `npm run test:styles -- --update-snapshots` 采集本地基线。
