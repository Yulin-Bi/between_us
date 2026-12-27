# 正式样式维护

`src/main.tsx` 只导入 `index.css`，包含基础、认证、共享控件和主题公共样式。会话恢复后，`src/app/app.tsx` 的登录保护组件为已登录用户加载 `member.css`，与当前页面一起等待样式就绪。欢迎页和注册、重置密码页无需下载内部业务样式。

- `foundation/tokens.css`：颜色、字号、间距等语义变量。
- `foundation/base.css`：全局排版、页面框架、基础元素与响应式规则。
- `foundation/fonts.css`：字体声明及信纸字体；相对字体路径以此文件为基准。
- `components/brand.css`：品牌、插画、页面基础组件。
- `components/controls.css`：跨页面的表单和控件。
- `features/*.css`：对应业务的布局与组件，直接修改所属文件。
- `theme/00-shared.css` 提供公共主题样式。`theme/member.css` 按顺序汇入内部业务主题 `01`～`09`。Demo 使用 `demo1-art.css` 一次汇入两部分。修改后运行 `npm run sync:styles` 同步至 `demo1/src/styles/`，由 `src/test/style-sync.test.ts` 校验一致性。

入口先加载基础样式和共享组件，再加载需要覆盖共享控件的业务规则。调整顺序会影响同等优先级的选择器，应连同具体页面验证。不要为修复局部问题在入口末尾新增全站覆盖文件。

样式回归测试 `npm run test:styles` 的本地基准默认保存在 `.gitignore` 忽略的 `tests/e2e-styles/snapshots/` 中，大范围重构前按需通过 `npm run test:styles -- --update-snapshots` 采集本地基线。
