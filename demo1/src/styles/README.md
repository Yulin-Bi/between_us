# 正式样式维护

`src/main.tsx` 只导入 `index.css`。样式按职责维护，不再增加 v15/v17/v18、polish 等按历史版本叠加的文件。

- `foundation/tokens.css`：颜色、字号、间距等语义变量。
- `foundation/base.css`：全局排版、页面框架、基础元素与响应式规则。
- `foundation/fonts.css`：字体声明及信纸字体；相对字体路径以此文件为基准。
- `components/brand.css`：品牌、插画、页面基础组件。
- `components/controls.css`：跨页面的表单和控件。
- `features/*.css`：对应业务的布局与组件，直接修改所属文件。

入口先加载基础样式和共享组件，再加载需要覆盖共享控件的业务规则。调整顺序会影响同等优先级的选择器，应连同具体页面验证。不要为修复局部问题在入口末尾新增全站覆盖文件。

本次整合使用整合前的 32 个正式页面，覆盖 375、390、1440 宽度和亮暗两种主题，比较截图和计算样式。整合前的基准保存在 `tests/e2e-styles/snapshots/`；`npm run test:styles` 用于样式回归。需要新基准时，应在修改前的版本采集并人工核对，不能直接用修改后的截图消除差异。
