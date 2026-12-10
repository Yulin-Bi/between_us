# 知间精简版自建 Supabase（2C4G 香港轻量服务器）

专为 **2C4G 轻量应用服务器** 裁剪的自建 Supabase 编排，仅保留知间 App 实际使用的 5 个核心容器：

| 容器 | 职责 | 预估内存 |
|---|---|---|
| `zhijian-sb-db` (`supabase/postgres:15.8.1.060`) | PostgreSQL 15 + `pgvector` + 72 条业务迁移与 RLS | ~300–450 MiB |
| `zhijian-sb-auth` (`supabase/gotrue`) | 邮箱密码登录、OTP 验证码、改密 | ~35 MiB |
| `zhijian-sb-rest` (`postgrest/postgrest`) | `public` 表与 RPC 自动 REST 接口 | ~25 MiB |
| `realtime-dev.supabase-realtime` (`supabase/realtime`) | 意愿卡 / 协商 / 空间实时推送 | ~140 MiB |
| `zhijian-sb-kong` (`kong:2.8.1`) | 统一 API 网关（`/auth/v1`、`/rest/v1`、`/realtime/v1`） | ~140 MiB |

> 相比官方 12+ 容器全家桶，省去了 Analytics (Logflare)、Vector、Studio、Storage、Imgproxy、Edge Runtime（`relationships` / `wish-cards` / `negotiation` 均已整合进 `agent-server`）。

## 常用运维命令

```bash
# 启动 / 重启
docker compose up -d

# 查看状态与内存
docker compose ps
docker stats --no-stream

# 手动立即备份（保留 14 天）
bash scripts/backup-db.sh
```
