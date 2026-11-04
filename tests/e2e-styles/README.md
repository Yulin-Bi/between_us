# 正式前端样式基准

执行 `npm run test:styles`，本地 Vite 使用拦截的后端响应，不访问云项目。

`snapshots/` 来自整合前的提交 `190c895`，涵盖 32 个路由、375/390/1440 宽度及亮暗主题。每个场景同时比较截图与 DOM 计算样式，截图不允许像素差异。本次基准在 Windows 和本机 Playwright Chromium 上采集，其他操作系统的字体渲染可能不同。

calendar 与 feedback 场景会渲染采集当天的日期（生活日历的「今天」格、说明信落款），`consolidation.spec.ts` 中已用 `page.clock` 把时钟固定到基准采集日；重新采集基准时需同步更新固定时间。

确认产品视觉变更后，可以使用 Playwright 的 `--update-snapshots` 有意更新对应场景。重构时应保留原基准并修正实现，不能用重新采集基准掩盖回归。

诊断差异时可设置 `STYLE_CASCADE_REPORT=1`，失败场景的匹配 CSS 规则将写到 `.tmp-build/style-results/`。截图、实际计算样式及差异图也位于此处。
