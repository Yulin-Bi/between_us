# 知间回归测试清单

记录运行时所用的 Git 提交、环境、浏览器宽度、账号角色、复现条件及最终状态。涉及隐私时，只记录匿名化断言、数量和失败位置。网页夹具、真实数据库、真实供应商、正式网页与 Android 真机分开验收。

## 自动化入口

在仓库根目录准备 Node 22、锁定依赖和 Playwright Chromium。按照 [CI](../.github/workflows/ci.yml) 配置四项公开环境变量。生产构建、夹具构建的输出目录须分开。Windows 并行测试分别设置 TEMP 和 TMP，避免进程争用同一构建目录和端口。

```sh
npm run typecheck
npm run lint
npm run check:docs
npm test -- --maxWorkers=2 --testTimeout=30000
npm run build -- --manifest
npx playwright test --config tests/playwright.admin.config.ts --workers=2
npx playwright test --config tests/playwright.p0.config.ts --workers=2
npx playwright test --config tests/playwright.p2.config.ts --workers=2
npx playwright test --config tests/playwright.p3.config.ts --workers=2
npx playwright test --config tests/playwright.p4.config.ts --workers=2
npx playwright test --config tests/playwright.memory.config.ts --workers=2
```

P0 和 memory 默认共用 5176，按顺序执行。主应用夹具应只指向测试域名或回环地址。首次安装浏览器可运行 `npx playwright install chromium`。`npm run test:e2e` 覆盖独立 Demo。`npm run test:live` 会访问真实服务并产生数据或模型费用，准备专用测试项目、账号与清理方案后再用。

进入 `agent-server/` 后可以运行以下命令。

```sh
uv sync --locked --extra dev --no-install-project
uv run --locked --extra dev --no-sync pytest -q -rs
```

本地无专用数据库时，统计、向量及性能相关的容器测试会跳过。只对一次性容器配置 `PERF_SYNTHETIC=yes` 和 `PERF_FIXTURE_DSN`，按 [数据库测试说明](../supabase/tests/README.md) 核对角色、迁移和隔离性。不要把这些测试指向正式数据库。

## 每个专项如何判定

| 专项 | 操作与通过条件 | 主要回归入口 |
| --- | --- | --- |
| 新用户 | 首登空目录时模拟一次初始化失败，重试不丢已有空间。并发加载只初始化一次，合法空结果不反复创建。注册前的邀请可在登录后继续，空名称不展示程序报错 | [新用户](../tests/e2e-memory/space-onboarding.spec.ts) |
| 助手智能 | 跨人隔离与授权开关优先，单轮查证交由模型自主决定；允许查备忘时保留标准 enum 与日期范围。将半年前偏好与后续更正的时间交换，模型能分辨更新时间。未确认的冲突请用户澄清 | [读取策略](../agent-server/tests/test_chat_decisions.py)、[工具输入](../agent-server/tests/test_chat_reads.py) |
| 私人待办 | 询问到期日时即使模型误调新增也不写入。明确要求改期时按原截止日找未完成事项。改期后只保留新回执供下一轮使用，重复请求不重复执行，页面另行编辑后旧回执失效 | [连续对话](../agent-server/tests/test_chat_continuity.py)、[日期筛选](../agent-server/tests/test_chat_filters.py)、[事务与回放](../src/test/chat-sources.test.ts) |
| 聊天草稿 | 在 375 和 390 像素宽度下从聊天编辑小邀请，预览时没有发送请求，确认后只发送一次，回退可见已发送状态。换账号或重新登录不能用旧引用恢复草稿 | [手机浏览器](../tests/e2e-p2/chat.spec.ts)、[草稿与会话](../src/features/assistant/chat/insight-panel.test.ts) |
| 双人关系 | 模拟发起成功后丢响应，同意图重试只创建一条。另一端先保存草稿，当前输入仍在，显式选版本后才能提交。双方同意后直接看到只读共识 | [协商恢复](../tests/e2e-memory/negotiation-recovery.spec.ts) |
| 私人整理 | 默认参考本人授权资料，支持底部抽屉真流式多轮表达对齐，授权、账号或稿件变化时丢弃旧响应。检查未授权私密不进入提案，公开确认稿与授权原稿正常保留 | [整理接口](../agent-server/tests/test_alignment_api.py)、[私人提示](../agent-server/tests/test_brief_alignment.py)、[保密与边界](../agent-server/tests/test_negotiation_private_intent.py) |
| 双稿与选择分享 | A 提交两份不同稿，B 默认看不到。预览、分享确认稿、换原稿、撤回分别用 B 的身份重查。修改后不继承分享。本人可回看旧单稿和新版双稿 | [手机版本回看](../tests/e2e-memory/negotiation-alignment.spec.ts)、[数据投影](../src/test/negotiation-context.test.ts)、[版本权限](../src/test/negotiation-editions.test.ts) |
| 弱网 | 停止或找回旧消息时保留新草稿。历史读失败可重试。周期任务完成时更新来信，权限读取失败不显示关闭 | [聊天](../tests/e2e-p2/chat.spec.ts)、[回顾](../tests/e2e-memory/review-recovery.spec.ts) |
| 隐私与账号 | A 打开操作页，登录态变为 B 或 A 重新登录，旧动作不能跨会话写入。撤销后旧码不可分享，旧票据不可跨会话使用，不回退平台 Key | [会话边界](../src/test/relationship-session.test.ts)、[票据](../agent-server/tests/test_personal_keys.py)、[清理](../src/test/deletion-archive-hygiene.test.ts) |
| 手机体验 | 320 和 375 宽、浅深色、300 高，Key 输入、错误、提交和返回均可见。Tab 循环与 Esc 只作用于顶层弹窗。另测真实输入法 | [模型设置](../tests/e2e-memory/model-settings.spec.ts)、[离线恢复](../tests/e2e-memory/mobile-recovery.spec.ts) |
| 长期使用 | 同时间戳、北京时间跨日、含百分号与下划线的检索用例按编号核对。新建或完成重复待办不污染随记、日期、关键词和另一账号缓存 | [备忘](../src/test/memo-actions.test.ts)、[保存](../tests/e2e-memory/notes-save.spec.ts) |
| 工程维护 | 新增测试也进入类型检查，文档链接可解析。构建包不含环境文件、调试映射或夹具地址。核对产物与提交一致 | [类型范围](../tsconfig.json)、[文档校验](../scripts/check-docs.mjs) |

## 上线和回退

参照 [运维手册](operations/DEPLOYMENT_AND_OPS.md) 做备份、隔离恢复、权限与网页回退演练。发布后检查就绪、版本、入口资源、专用双账号登录、私密记录不可跨读、双方确认后的最终状态。结束时核实测试账号、关系、个人记录、聊天、记忆与向量的剩余数量。异常先保留不含凭据的证据，按相应版本的回退步骤恢复。
