# seed/ —— 手动测试数据脚本（不进入迁移链）

这个目录存放**按需手动执行**的测试/联调数据脚本，Supabase CLI 不会自动运行它们。

## 规则

1. `supabase/migrations/` 只放结构变更（DDL）和与之绑定的幂等回填；
   清空业务表、插入测试账号数据、批量修改授权状态，一律放这里。
2. 授权状态（`ai_permissions` 等）只能由用户在界面上的操作产生，
   不要用脚本批量开启——调度器未就绪时会触发 `review_runtime_guard`
   的 `SCHEDULER_UNAVAILABLE` 保护，还会覆盖用户关闭分析的选择。
3. 执行方式：Supabase Dashboard → SQL Editor，或 psql 连对应环境。
   执行前确认连的是哪个环境，避免把测试数据写进生产。

## 文件

- `tokyo-test-data.sql` —— 东京测试环境「关系建议」流程联调数据
  （开启测试空间建议权限 + 来源方负面情绪 + 一条带标题的建议）。

## 历史

以下迁移曾在 2026-10-24/25 作为临时数据操作混入正式迁移链，2026-10-25
按 P0-01（docs/reports/PROJECT_REVIEW_2026-10-25.md）移出；东京库已执行过、
效果保留（测试数据即当前状态），本地迁移链已与其对齐（migration repair）：

- `202610240022_clear_replies.sql` —— 清空 wish_card_replies（旧测试数据）
- `202610240023_clear_wish_cards.sql` —— 清空 relationship_wish_cards（时间格式从自由文本改 ISO 日期，旧卡片不兼容，当时按"不留旧数据"决策清空）
- `202610240026_test_advice.sql` —— 插入测试建议（无标题旧版）
- `202610240028_advice_test_data.sql` —— 开启测试空间建议 + 插入来源方负面情绪
- `202610250030_advice_test_v2.sql` —— 清空建议并插入带标题新版测试数据
