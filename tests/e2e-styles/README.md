# 正式前端样式基准

执行 `npm run test:styles`，本地 Vite 使用拦截的后端响应，不访问云项目。

`snapshots/` 已从 Git 仓库移出（避免 30+ MB 二进制截图膨胀仓库体积），已在 `.gitignore` 中忽略。本地做大范围样式重构前，请先执行 `npm run test:styles -- --update-snapshots` 在修改前的版本上按需采集本地基准，重构后再运行 `npm run test:styles` 对比差异。

calendar 与 feedback 场景会渲染采集当天的日期（生活日历的「今天」格、说明信落款），`consolidation.spec.ts` 中已用 `page.clock` 把时钟固定到基准采集日；重新采集基准时需同步更新固定时间。

诊断差异时可设置 `STYLE_CASCADE_REPORT=1`，失败场景的匹配 CSS 规则将写到 `.tmp-build/style-results/`。截图、实际计算样式及差异图也位于此处。
