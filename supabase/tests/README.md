# 数据库迁移、权限与并发测试

在仓库根目录运行。先核对[迁移目录](../migrations)和[目标结构](../../docs/architecture/README.md#数据库结构与迁移)。文件名中的编号可能不连续。

## 本地 SQL 和权限

`npm test` 包含 [PGlite 数据库测试](../../src/test/database.test.ts)。它按文件名排序执行迁移，用合成的 `auth.users`、`auth.uid()` 和 A/B/C 三个身份验证角色授权、RLS 和事务行为。另有[记忆依赖升级](../../src/test/memory-layout-upgrade.test.ts)、[提取队列退役](../../src/test/memory-outbox-retirement.test.ts)和[建议任务升级](../../src/test/advice-job-upgrade.test.ts)等用例。

## PostgreSQL 真实连接

[CI](../../.github/workflows/ci.yml)使用单独的 PostgreSQL 15 容器运行 [P4 回归](../../scripts/test-p4-postgres.mjs)。脚本用 `docker exec` 和 `psql` 创建临时数据库，执行迁移及并发场景，结束时清理本次临时库。先准备专用测试容器，不要指向生产或存有业务数据的容器。

```powershell
# 设置为已经启动的隔离测试容器名
$env:TEST_POSTGRES_CONTAINER = 'zhijian-ci-postgres'
npm run test:p4:postgres
```

重点检查并发完成待办只生成一次后续事项、过时保存被拒绝、相同时间戳的约定分页稳定，以及建议任务的并发领取与重试。

## 恢复与业务验收

升级现有库时，另外用备份恢复副本演练待执行迁移。空库全量测试无法覆盖旧数据和历史授权。先验证[隔离恢复](../../infra/supabase-selfhost/scripts/restore-drill.sh)，再核对表、视图、权限和业务数据保留情况。

网关 JWT、实际邮件、Realtime 网络推送与多设备重连需要在独立服务栈或专用测试账号上验证。检查并发邀请、跨账号隔离和撤权时，分别记录用户可见结果与最终数据库状态。
