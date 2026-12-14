# 知间 · 生产部署、域名与运维配置

更新：2026-12-13。记录当前香港轻量服务器（`zhijianapp.online`）的全部基础设施配置、网络调优、CDN 接入与日常发版命令。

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
├── web/                  # Caddy 固定挂载点，包含 .current、.releases/、.immutable/
├── agent-server/         # openJiuwen 后端源码、Dockerfile、docker-compose.prod.yml、Caddyfile、.env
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

- `/assets/*`：Vite 哈希资源从跨版本目录读取，成功响应带 `public, max-age=31536000, immutable`。缺失的哈希文件返回 `404` 和 `no-store`。非哈希资源与图标从当前版本读取，缓存 600 秒。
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
- 定时任务：服务器 `crontab` 每日 **北京时间 19:30** 自动执行逻辑备份（PostgreSQL custom archive，先经 `pg_restore --file=/dev/null` 校验通过后再落盘），本地默认保留 **最新 7 份已校验归档**。`BACKUP_KEEP` 可调整保留数，最低 2。手动备份也计入份数。上传或校验失败时保留既有文件，旧格式备份另行归档。
- 手动立即备份：

```bash
ssh zhijian-hk "bash ~/zhijian/supabase-selfhost/scripts/backup-db.sh"
```

备份使用 PostgreSQL custom archive，包含认证、业务和向量数据、ACL、RLS 与 publication。角色的全局配置由同版本 Supabase 镜像及服务器环境另行初始化。生产备份需配置独立存储挂载点 `BACKUP_OFFSITE_DIR` 和 `age` 公钥 `BACKUP_AGE_RECIPIENT`。脚本只发送加密副本，解密私钥留在恢复端。异地存储单独设置保留期。

在独立运维机先解密归档，再用 [隔离恢复脚本](../../infra/supabase-selfhost/scripts/restore-drill.sh) 演练。脚本启动无网络的临时容器，检查 Auth、RLS、授权、Realtime publication 和向量索引，结束后移除临时容器。Supabase 自带的 `issue_*` 事件触发器和一项 GraphQL 包装函数授权由服务栈初始化管理。保存归档时间、恢复耗时和验证结果。恢复窗口还需在隔离服务栈验证登录、Realtime 订阅与向量查询。

```bash
bash infra/supabase-selfhost/scripts/restore-drill.sh /secure/zhijian-pg-example.dump
```

为演练设置 `RESTORE_REPORT_DIR` 时，脚本校验成功后会在该目录生成 `restore-drill.latest`。将这份记录放进 Agent 的 `/backups` 挂载目录，看板会分别显示最近本地归档和通过演练的归档。记录只包含时间和归档文件名。恢复脚本按 101 及以后版本核对列权限和后台读权限，空白镜像中为 Realtime 补齐不可登录的对象所有者，使用合成身份验证行级隔离和向量运算。备份脚本失败或演练回执超过 30 天会写本机系统日志 `zhijian-backup`，管理台将超过 30 小时的本机归档标为过期。

---

## 6. 日常发版与运维命令

### 6.1 前端版本切换与回滚

`~/zhijian/web` 是 Caddy 的固定挂载点。发布脚本先校验上传的版本和 Vite manifest，再原子替换 `.current` 链接。所有版本的 Vite 哈希资源保存在 `.immutable/assets/`，旧标签页和回滚都能继续加载。脚本保留历史版本和哈希文件，发版时可用 `du -sh ~/zhijian/web/{.releases,.immutable}` 查看占用。

**首次迁移现有站点**。从项目根目录执行以下命令。`legacy` 是现有站点的回滚版本号。**务必先执行 `bootstrap legacy` 生成 `.current` 软链和 `.immutable/assets/`，确认成功后再上传和热重载 Caddyfile**（若跳过初始化直接重载 Caddy，会因 `/srv/web/.current` 尚未创建导致全站 404）。

```powershell
scp scripts/publish-web.py zhijian-hk:~/zhijian/publish-web.py
if ($LASTEXITCODE -ne 0) { throw '发布脚本上传失败' }
ssh zhijian-hk 'python3 ~/zhijian/publish-web.py bootstrap legacy'
if ($LASTEXITCODE -ne 0) { throw '现有版本初始化失败' }
scp agent-server/Caddyfile zhijian-hk:~/zhijian/agent-server/Caddyfile
if ($LASTEXITCODE -ne 0) { throw 'Caddy 配置上传失败' }
ssh zhijian-hk 'docker exec zhijian-caddy caddy validate --config /etc/caddy/Caddyfile && docker exec zhijian-caddy caddy reload --config /etc/caddy/Caddyfile'
```

> 说明：`bootstrap` 会保留 `~/zhijian/web` 根目录原有的旧 `index.html`/`assets/` 作为兜底，新 Caddyfile 生效后所有流量只读取 `.current` 与 `.immutable`；待连续稳定发版后再按需清理旧散落文件即可。

**日常发布**。在已审核的提交上构建。发布编号含 Git 提交号，同一提交重发时调整 `r1` 后缀。`vite.config.ts` 会在 `build` 阶段强制校验 `VITE_SUPABASE_URL`、`VITE_SUPABASE_PUBLISHABLE_KEY`、`VITE_AGENT_SERVER_URL` 与 `VITE_PUBLIC_WEB_URL`，干净检出或 CI 构建前需先提供 `.env` 或对应环境变量。

```powershell
New-Item -ItemType Directory -Force "$PWD\.tmp-build\esbuild-tmp" | Out-Null
$env:TEMP = "$PWD\.tmp-build\esbuild-tmp"; $env:TMP = $env:TEMP
$release = "$(git rev-parse --short=12 HEAD)-r1"
npm run build -- --manifest
if ($LASTEXITCODE -ne 0) { throw 'Web 构建失败' }
$staging = (ssh zhijian-hk 'mktemp -d ~/zhijian/.web-incoming.XXXXXXXX').Trim()
if ($LASTEXITCODE -ne 0 -or $staging -notmatch '^/[\w./-]+/\.web-incoming\.[A-Za-z0-9]+$') { throw '未能创建上传目录' }
scp -r dist "zhijian-hk:${staging}/"
if ($LASTEXITCODE -ne 0) { throw '构建产物上传失败' }
ssh zhijian-hk "python3 ~/zhijian/publish-web.py publish '$release' '$staging/dist' && rm -rf -- '$staging'"
```

平时切换版本无需热重载 Caddy。发布后持续刷新首页，检查旧标签页的懒加载，并用以下命令回滚到指定版本，再检查入口与静态资源。`legacy` 可替换为历史发布编号。

```powershell
ssh zhijian-hk 'readlink ~/zhijian/web/.current'
ssh zhijian-hk 'python3 ~/zhijian/publish-web.py rollback legacy'
```

### 6.2 `agent-server` 后端发版

`Dockerfile` 已拆分依赖层缓存，仅改业务代码重构建约 6 秒：

```powershell
scp -r agent-server/app zhijian-hk:~/zhijian/agent-server/
scp agent-server/Dockerfile agent-server/pyproject.toml agent-server/uv.lock agent-server/docker-compose.prod.yml zhijian-hk:~/zhijian/agent-server/
scp agent-server/scripts/deploy-verified.sh zhijian-hk:~/zhijian/agent-server/scripts/
# 在服务器的 agent-server 目录中，指定隔离测试通过的镜像 ID
bash scripts/deploy-verified.sh "$VERIFIED_IMAGE_ID"
```

发版记录使用同一 Git 提交号关联 Web 发布编号、Agent 实际运行的镜像 ID 和数据库已执行的迁移版本。可用 `ssh zhijian-hk "docker inspect --format '{{.Image}}' zhijian-agent-server"` 查看运行镜像。数据库变更记录本次已应用的 [迁移文件](../../supabase/migrations)。

本批 Web 发版前先应用迁移 `202612130079_plaza_and_drift_sea.sql`（广场与回声海表结构、严格 RLS 与安全 RPC）并执行 `NOTIFY pgrst, 'reload schema'`。香港 Agent 的 `agent-server/.env` 设 `LLM_MODEL=deepseek-flash`（后端对 `deepseek-flash` 自动附带 `thinking={"type":"disabled"}` 以保持 `openjiuwen==0.1.22` 的对话/工具调用协议），若同步更新了锁定摘要的 Caddy 镜像，可执行 `docker compose -f docker-compose.prod.yml up -d --build` 一并更新。后台记忆提炼按北京时间 00:30–08:30 调度，供应商按其独立计费时段结算。

前端依赖由 `npm ci` 安装，Agent 依赖由 `uv.lock` 和 `uv sync --locked` 安装。2026-12-11 使用 npm 官方源复核时，生产依赖报告 0 项，完整开发工具链报告 6 项。React Router 已在原主版本内升级。开发侧剩余项涉及 Vitest 及其 Worker 依赖，以及打包工具的归档和文件匹配依赖。CI 用 [项目工作流](../../.github/workflows/ci.yml) 跑类型、Lint、浏览器、Python 和 PostgreSQL 15 完整迁移回归。

### 6.3 内置零原文运维看板（`/admin`）

- 看板地址：`https://api.zhijianapp.online/admin`（零额外容器，直接由 `agent-server` 提供）。
- 鉴权方式：校验请求头 `X-Admin-Secret` 与服务器 `~/zhijian/agent-server/.env` 中的 `ADMIN_DASHBOARD_SECRET`。
- 运行总览每分钟分别读取 `/ready` 和监控快照。刷新失败时显示上一次成功时间，统计连接不可用时将相关数据标为待确认。生产 Compose 默认显示「香港生产」，可通过 `ADMIN_ENVIRONMENT_LABEL` 配置。
- 资源使用率达到 85%、备份超过 30 小时或调度心跳和队列等待达到两个调度间隔时进入关注清单。模型失败率在近一小时至少记录 10 次调用、至少失败 3 次且失败率达到 10% 时提示。DeepSeek 余额单独显示，数据通常缓存 5 分钟。
- 任务页默认显示待处理和失败任务。预览只读取数据，实际执行单独确认。记忆与向量任务也会处理已到期的账号注销。用户、空间、记忆及业务趋势可在业务数据区查看。

### 6.4 线上健康与 CDN 验收

- `/health` 反映 Agent 进程存活，同时返回配置摘要。
- `/ready` 同时探测 Supabase Auth、PostgREST 的实际表读取，以及使用 `MEMORY_VECTOR_BACKEND=pgvector` 时的向量库。依赖不可用返回 `503` 和分项状态，单项超时 2 秒，进程内复用检查结果 5 秒。模型和 Embedding 配置可在 `/health` 查看。
- 生产 Compose 用 `/ready` 标记 Agent 容器健康。Caddy 随容器启动，可继续提供前端和邮件模板。
- **排障注意**：
  - 若 `agent-server` 启动瞬间因 PostgreSQL 短暂抖动导致 `DualDomainMemoryService.initialize()` 失败，`/ready` 的 `pgvector` 会保持 `unavailable`（容器标记 `unhealthy`）而非静默放行，确认数据库恢复后执行 `docker compose -f docker-compose.prod.yml restart agent-server` 即可恢复。
  - 后端 Supabase HTTP 桥接层采用 **fail-closed 重试策略**：仅对 `GET/HEAD` 与显式只读白名单 RPC 允许发送后重试；对带副作用的写 RPC，仅在建立连接前失败（`ConnectError`/`ConnectTimeout`/`PoolTimeout`）时重试，发送后若遇超时或 `502/503/504` 不重放，直接返回 `502 UPSTREAM_WRITE_UNCERTAIN` 避免重复写入。
  - 若涉及数据库 RPC 签名变更，务必先预构建独立标签的新镜像并在隔离库验证。为数据库建立回退点，在兼容窗口以 `supabase_admin` 执行 SQL 迁移并 `NOTIFY pgrst, 'reload schema'`，随即运行 `bash scripts/deploy-verified.sh "$VERIFIED_IMAGE_ID"`。脚本固定生产配置、项目名和网络，校验端口与 `/ready`，失败时恢复上一镜像。数据库恢复需要独立判断，避免覆盖新写入。

```powershell
# 前端与 CDN 命中检查
curl.exe -sSI https://zhijianapp.online/ | Select-String -Pattern "HTTP/|server:|cf-cache-status|cache-control"
# agent-server 健康检查
curl.exe -sS https://api.zhijianapp.online/health
curl.exe -si https://api.zhijianapp.online/ready
# 自建 Supabase Auth 健康检查
curl.exe -sS https://db.zhijianapp.online/auth/v1/health
# 服务器容器与资源状态
ssh zhijian-hk "free -h && df -h / && docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'"
```
