# 知间 · 生产部署、域名与运维配置

更新：2026-12-11。记录当前香港轻量服务器（`zhijianapp.online`）的全部基础设施配置、网络调优、CDN 接入与日常发版命令。

> 安全约定：本文档不存放任何明文密码、API Key、SMTP 授权码或数据库口令；所有敏感配置仅位于服务器 `.env` 与本机 `.env.local`。

---

## 1. 服务器与 SSH 接入

| 项目 | 配置 |
| --- | --- |
| 云厂商 / 地域 | UCloud 香港轻量应用云主机（2 核 4 GB 内存 / 80 GB 磁盘 / 30 Mbps 峰值 / 800 GB 月流量） |
| 公网 IP | `165.154.159.245` |
| 系统 / 交换分区 | Ubuntu 24.04 LTS + `2 GB` swap（内存常态占用 ~710 MiB / 3.82 GiB，空闲 ~2.6 GiB） |
| SSH 别名 | 本机 `~/.ssh/config` 已配置 `Host zhijian-hk`（用户 `ubuntu`，密钥 `~/.ssh/id_rsa`），VS Code Remote-SSH 可直接连接 `zhijian-hk` |

### 服务器目录布局

```text
/home/ubuntu/zhijian/
├── web/                  # 正式前端静态构建产物（绑定挂载到 zhijian-caddy:/srv/web）
├── agent-server/         # openJiuwen 后端源码、Dockerfile、docker-compose.yml、Caddyfile、.env
└── supabase-selfhost/    # 精简 5 容器自建 Supabase、.env、volumes/、scripts/backup-db.sh、backups/
```

### 运行中的 7 个 Docker 容器（共享网络 `zhijian-net`）

| 容器名 | 作用 |
| --- | --- |
| `zhijian-caddy` | 443/80 HTTPS 自动证书、静态前端、API/DB 反向代理、内网 `:8090` 邮件模板服务 |
| `zhijian-agent-server` | Python 3.12 + `openjiuwen==0.1.22` 后端与后台自治调度器（监听 `8000`） |
| `zhijian-sb-db` | PostgreSQL 15.8 + `pgvector` 主库 |
| `zhijian-sb-auth` | GoTrue v2.170.0 邮箱认证与 6 位 OTP 验证码服务 |
| `zhijian-sb-rest` | PostgREST v12.2.8 REST / RPC 接口 |
| `realtime-dev.supabase-realtime` | Realtime v2.34.47 WebSocket 实时推送 |
| `zhijian-sb-kong` | Kong 2.8.1 Supabase 统一 API 网关 |

---

## 2. 域名、Cloudflare CDN 与 Caddy 配置

### DNS 与 CDN 分流（Cloudflare Free）

域名 `zhijianapp.online` 的权威 NS 已托管至 Cloudflare（`crystal.ns.cloudflare.com` / `sid.ns.cloudflare.com`），源站全部指向 `165.154.159.245`：

| 主机记录 | 目标域名 | 代理模式 | 用途 |
| --- | --- | --- | --- |
| `@` | `zhijianapp.online` | **已代理（橙色云朵）** | 正式前端，静态资源经 Cloudflare 边缘节点缓存加速 |
| `www` | `www.zhijianapp.online` | **已代理（橙色云朵）** | 301 永久跳转到 `https://zhijianapp.online` |
| `api` | `api.zhijianapp.online` | **仅 DNS（灰色云朵）** | `agent-server` 接口与 SSE 流式响应直连 |
| `db` | `db.zhijianapp.online` | **仅 DNS（灰色云朵）** | 自建 Supabase Auth / REST / Realtime WebSocket 直连 |

### Cloudflare 关键开关

- **SSL/TLS 加密模式**：必须设为 **`Full (strict)`（完全严格）**（源站 Caddy 持有有效 Let's Encrypt 证书；切勿设为 `Flexible`，否则会 301 死循环）。
- **Always Use HTTPS**：开启（HTTP 请求在边缘直接 301 跳转 HTTPS）。
- **Automatic HTTPS Rewrites**：开启（消除混合内容风险）。
- **服务器防火墙**：UCloud 放行 `80/443` 全网访问，服务器 `ufw` 为关闭态；因 `api`/`db` 为灰云直连，**不要**把 443 端口限制为仅允许 Cloudflare IP。

### Caddy 缓存与路由策略（[agent-server/Caddyfile](../../agent-server/Caddyfile)）

- `/assets/*`：缺失哈希文件直接返回 `404`（不回落 `index.html`）；`.js / .css / .woff2` 带 `public, max-age=31536000, immutable`（Cloudflare 自动 `HIT`）；贴图与图标 `public, max-age=600`。
- 其余 SPA 路由（`/`、`/settings/*`、`/spaces/*` 等）：重写至 `/index.html` 且返回 `Cache-Control: no-cache`（Cloudflare `DYNAMIC`），发新版不会卡旧入口。
- `api.zhijianapp.online` 与 `db.zhijianapp.online`：开启 `flush_interval -1` 保证 SSE 与 WebSocket 零缓冲透传。

---

## 3. 邮件 SMTP 与 6 位 OTP 验证码模板

- **发信服务**：腾讯企业邮 `smtp.exmail.qq.com:465`（SSL），发件人 `知间 APP <biyulin@njust.edu.cn>`，授权码保存在服务器 `~/zhijian/supabase-selfhost/.env` 的 `SMTP_PASS`。
- **模板文件**：位于 [infra/supabase-selfhost/volumes/auth-templates](../../infra/supabase-selfhost/volumes/auth-templates)（`confirmation.html` 与 `recovery.html`），采用 Mango 6 位中文验证码样式，通过 `zhijian-caddy` 内网 `:8090` 端口提供给 `zhijian-sb-auth` 读取。
- **前端校验**：注册与重置密码均为 6 位 OTP；已注册邮箱重复发起注册时前端主动提示「该邮箱已注册，可直接登录或重置密码」。

---

## 4. 服务器网络调优（持久化）

香港国际线路（Global BGP）晚高峰存在跨网高 RTT，且宿主机 `eth0` 的 MTU 为 `1452` 而 Docker 网桥 MTU 为 `1500`。服务器已安装开机自启调优服务：

- `/etc/sysctl.d/99-zhijian-net.conf`：`net.core.default_qdisc = fq`、`net.ipv4.tcp_congestion_control = bbr`、`net.ipv4.tcp_mtu_probing = 1`。
- `/etc/systemd/system/zhijian-net-tune.service`：开机自动执行 `tc qdisc replace dev eth0 root fq` 并添加 `iptables -t mangle` 的 `TCPMSS --clamp-mss-to-pmtu` 规则，彻底消除 Docker 1500/1452 分片黑洞。

---

## 5. 数据库自动备份

- 备份脚本：[infra/supabase-selfhost/scripts/backup-db.sh](../../infra/supabase-selfhost/scripts/backup-db.sh)
- 定时任务：服务器 `crontab` 每日 **北京时间 03:30** 自动执行逻辑备份（`pg_dump` gzip 压缩），默认保留 **14 天**。
- 手动立即备份：

```bash
ssh zhijian-hk "bash ~/zhijian/supabase-selfhost/scripts/backup-db.sh"
```

---

## 6. 日常发版与运维命令

### 6.1 前端发版（零停机，不影响后端）

> **重要**：`~/zhijian/web` 是 Docker bind-mount 挂载目录，**必须原地替换目录内文件**，切勿 `mv` 替换整个 `~/zhijian/web` 目录本身（否则 Caddy 容器仍指向旧 inode，需要 `docker restart zhijian-caddy`）。

在 Windows PowerShell（项目根目录）执行：

```powershell
New-Item -ItemType Directory -Force "$PWD\.tmp-build\esbuild-tmp" | Out-Null
$env:TEMP = "$PWD\.tmp-build\esbuild-tmp"; $env:TMP = $env:TEMP
npm run build
tar -C dist -czf .tmp-build/web-dist.tgz .
scp .tmp-build/web-dist.tgz zhijian-hk:/tmp/web-dist.tgz
ssh zhijian-hk "find ~/zhijian/web -mindepth 1 -delete && tar -xzf /tmp/web-dist.tgz -C ~/zhijian/web && rm -f /tmp/web-dist.tgz"
Remove-Item -Force .tmp-build/web-dist.tgz
```

如修改了 `agent-server/Caddyfile`，同步并热重载 Caddy：

```powershell
scp agent-server/Caddyfile zhijian-hk:~/zhijian/agent-server/Caddyfile
ssh zhijian-hk "docker exec zhijian-caddy caddy validate --config /etc/caddy/Caddyfile && docker exec zhijian-caddy caddy reload --config /etc/caddy/Caddyfile"
```

### 6.2 `agent-server` 后端发版

`Dockerfile` 已拆分依赖层缓存，仅改业务代码重构建约 6 秒：

```powershell
scp -r agent-server/app zhijian-hk:~/zhijian/agent-server/
ssh zhijian-hk "cd ~/zhijian/agent-server && docker compose -f docker-compose.prod.yml up -d --build agent-server"
```

### 6.3 内置零原文运维看板（`/admin`）

- 看板地址：`https://api.zhijianapp.online/admin`（零额外容器，直接由 `agent-server` 提供）。
- 鉴权方式：校验请求头 `X-Admin-Secret` 与服务器 `~/zhijian/agent-server/.env` 中的 `ADMIN_DASHBOARD_SECRET`。
- 监控内容：宿主机内存/Swap/磁盘/负载、PostgreSQL 库体积与连接数、`/backups` 最近自动备份状态、DeepSeek 实时余额（5 分钟缓存）、近 7 日业务趋势与聚合计数（**零用户隐私原文**）、后台 Worker 队列与报错码、以及安全的干跑/手动巡检按钮。

### 6.4 线上健康与 CDN 验收

```powershell
# 前端与 CDN 命中检查
curl.exe -sSI https://zhijianapp.online/ | Select-String -Pattern "HTTP/|server:|cf-cache-status|cache-control"
# agent-server 健康检查
curl.exe -sS https://api.zhijianapp.online/health
# 自建 Supabase Auth 健康检查
curl.exe -sS https://db.zhijianapp.online/auth/v1/health
# 服务器容器与资源状态
ssh zhijian-hk "free -h && df -h / && docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'"
```
