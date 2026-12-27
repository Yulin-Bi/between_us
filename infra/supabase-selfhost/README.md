# 知间精简版自建 Supabase（2C4G 香港轻量服务器）

专为 **2C4G 轻量应用服务器** 裁剪的自建 Supabase 编排，仅保留知间 App 实际使用的 5 个核心容器：

| 容器 | 职责 | 预估内存 |
|---|---|---|
| `zhijian-sb-db` (`supabase/postgres:15.8.1.060`) | PostgreSQL 15、`pgvector`、[业务表与 RLS](../../docs/architecture/README.md#数据库结构与迁移) | ~300–450 MiB |
| `zhijian-sb-auth` (`supabase/gotrue`) | 邮箱密码登录、OTP 验证码、改密 | ~35 MiB |
| `zhijian-sb-rest` (`postgrest/postgrest`) | `public` 表与 RPC 自动 REST 接口 | ~25 MiB |
| `realtime-dev.supabase-realtime` (`supabase/realtime`) | 心意卡、协商和空间的实时推送 | ~150–200 MiB |
| `zhijian-sb-kong` (`kong:2.8.1`) | 统一 API 网关（`/auth/v1`、`/rest/v1`、`/realtime/v1`） | ~140 MiB |

> 相比官方 12+ 容器全家桶，省去了 Analytics (Logflare)、Vector、Studio、Storage、Imgproxy、Edge Runtime（`relationships` / `wish-cards` / `negotiation` 均已整合进 `agent-server`）。

## 常用运维命令

在部署机的 `supabase-selfhost` 目录执行。先核对 `.env` 和外部网络 `zhijian-net`。PostgREST 与 Realtime 通过该 Compose 项目的默认网络连接数据库和 Kong。启动容器后，按[发布步骤](../../docs/operations/DEPLOYMENT_AND_OPS.md#发布顺序与兼容性)核对业务迁移。

```bash
# 启动 / 重启
docker compose up -d

# 查看状态与内存
docker compose ps
docker stats --no-stream

# 手动生成并校验一份本机备份
bash scripts/backup-db.sh
```

[备份脚本](scripts/backup-db.sh)按份数轮换。`BACKUP_KEEP` 默认为 7，允许 2 至 9999，手动备份也占用名额。脚本先用 `pg_restore` 读取归档，配置 `BACKUP_OFFSITE_DIR` 和 `BACKUP_AGE_RECIPIENT` 后才会额外写出加密副本。

归档可读不代表恢复成功。用[隔离恢复脚本](scripts/restore-drill.sh)验证选定版本的备份，另行核对异机恢复与业务流程。详见[备份与恢复](../../docs/operations/DEPLOYMENT_AND_OPS.md#5-数据库自动备份)和[数据库回归说明](../../supabase/tests/README.md)。

## 实时连接容量

Realtime v2.34.47 单租户 `realtime-dev` 使用 320 个连接的上限，每秒加入和事件配置均保持 100。一个用户可打开多个标签页，每个标签页可以订阅多个频道。接近上限时第一个频道可能成功，后续频道仍可能被拒。按 250 个活跃连接规划，超过这个数先观察订阅就绪时间、频道拒绝、数据库负载和消息延迟。容量复测需覆盖双频道、空间成员权限和集中断线。订阅记录数会受过滤器数量和旧记录延迟清理影响，不能直接折算成当前连接数。

仅对已初始化的单租户执行以下步骤。先备份并在隔离库演练。确认 `.env` 中 `REALTIME_SEED_SELF_HOST=false` 且已在运行的容器中生效，避免重启时重置租户。初次调整先停 Realtime，按需运行 [轮询配置](scripts/tune-realtime.sql) 将 CDC 间隔调至 250 毫秒，再用[容量脚本](scripts/realtime-capacity.sql)调整上限。此操作会短暂中断实时推送。数据库业务迁移无需变动。

```bash
(
  set -eu
  rt=realtime-dev.supabase-realtime
  test "$(docker exec "$rt" printenv SEED_SELF_HOST)" = false
  docker stop "$rt"
  trap 'docker start "$rt"' EXIT
  # 回退至 200 时将 off 改为 on。脚本拒绝未知的租户或限额。
  docker exec -i zhijian-sb-db psql -X -U supabase_admin -d postgres \
    -v rollback_capacity=off < scripts/realtime-capacity.sql
)
```

重启后检查容器健康以及 `_realtime.tenants` 中的 `max_concurrent_users`、`max_joins_per_second`、`max_events_per_second`。用两个测试账号验证频道就绪、对方写入、断线期间补读和恢复后的下一次推送。详见[订阅与恢复机制](../../docs/architecture/README.md)。
