# 知间精简版自建 Supabase（2C4G 香港轻量服务器）

专为 **2C4G 轻量应用服务器** 裁剪的自建 Supabase 编排，仅保留知间 App 实际使用的 5 个核心容器：

| 容器 | 职责 | 预估内存 |
|---|---|---|
| `zhijian-sb-db` (`supabase/postgres:15.8.1.060`) | PostgreSQL 15、`pgvector`、[业务表与 RLS](../../docs/architecture/README.md#数据库结构与迁移) | ~300–450 MiB |
| `zhijian-sb-auth` (`supabase/gotrue`) | 邮箱密码登录、OTP 验证码、改密 | ~35 MiB |
| `zhijian-sb-rest` (`postgrest/postgrest`) | `public` 表与 RPC 自动 REST 接口 | ~25 MiB |
| `realtime-dev.supabase-realtime` (`supabase/realtime`) | 心意卡、协商和空间的实时推送 | ~140 MiB |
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
