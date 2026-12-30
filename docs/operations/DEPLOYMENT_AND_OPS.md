# 知间 · 生产部署、域名与运维配置

### 2026-12-27 Agent、网页与小智 MCP

本节于 2026-12-30 按线上实际状态补记，当时未留下发布记录，因此只记录可核实的事实。网页 `.current` 指向 `.releases/apk-notice-v2-20261227`，Agent 镜像 ID 为 `sha256:c4c1420f60a9748a79aff0b72837c5a1bdc5b4cfb836a37d188345f5b9f30642`。正式库已应用到迁移 193（以 193 独有的 `private.advice_sender_pref_hash` 函数核实），`public` 与 `private` 合计 80 张表。同日新增容器 `zhijian-xiaozhi-mcp`。Android 发包情况未记录。

网页和 Agent 的回退目标为下一节记录的 2026-12-22 版本。回退前须核对兼容性：迁移 173–193 不在本手册的回退范围内，应用回退不会撤销数据库迁移。

### 2026-12-22 决赛体验与助手自主查询

北京时间 22:23，正式数据库、Agent 和网页已完成切换。网页版本为 `sync172-26807a49`，Agent 镜像短 ID 为 `3e0e2d079c2d`。数据库在同一事务应用迁移 169–172，`public` 和 `private` 共 75 张表。Android 未更新。

- 升级前备份数据库、Agent 源文件与旧网页。隔离恢复后验证迁移、事务回滚、再次应用、角色权限、向量索引和旧接口。网页在隔离目录往返切换，核对 107 组压缩资源。候选镜像 895 项测试通过，前端 672 项通过。
- 正式网页用两个合成账号在 375、390 像素视口验证登录、邀请、私人记录、双稿回看、选择分享和收回。共同建议首次生成返回 422，保留两份稿件。手动重试后生成成功，双方接受同一版后显示只读约定。未确定首次被拦截的具体原因。
- 两个账号各有 1 条和 2 条当天到期且未完成的待办。对同一句“今天到期未完成的待办有几条”分别答 1、2。补充问法、逾期和明日统计也与记录一致。5 次均检查工具来源和消息回读。此项为定向复测，不替代长时间稳定性验证。
- 测试账号和关联数据清理后 15 项残留计数均为零。33 项业务快照中仅记忆审计增加 3 条。就绪检查、后台监听和网页新旧入口通过。
- 回退前确认当前版本及备份可用性，暂停受影响写入并另做新备份。前一版网页为 `p32-ui-23229cf6-r1`，Agent 为 `fba2f371177c`。保留兼容的数据库结构和本次新增数据。旧服务缺少新的授权与历史过滤保护，恢复服务前必须复测隐私边界。数据库回退步骤见[历史发布记录](RELEASE_HISTORY.md)第三十二阶段一节，只适用于当时版本。

第 15–32 阶段的发布记录与当时的回退步骤已归档到[历史发布记录](RELEASE_HISTORY.md)。这些回退步骤都以“确认没有后续发布”为前提，现已失效，仅作追溯；当前回退入口以上文最新发布小节为准。

---

## 1. 服务器与 SSH 接入

| 项目 | 配置 |
| --- | --- |
| 云厂商 / 地域 | UCloud 香港轻量应用云主机（2 核 4 GB 内存 / 80 GB 磁盘 / 30 Mbps 峰值 / 800 GB 月流量） |
| 连接入口 | 使用 SSH 别名 `zhijian-hk`。需要核对源站地址时，以云主机控制台和当前 DNS 记录为准。 |
| 系统 / 交换分区 | Ubuntu 24.04 LTS，2 GB swap。实时用量见文末检查命令。 |
| SSH 别名 | 本机 `~/.ssh/config` 已配置 `Host zhijian-hk`（用户 `ubuntu`，密钥 `~/.ssh/id_rsa`），VS Code Remote-SSH 可直接连接 `zhijian-hk` |

### 服务器目录布局

```text
/home/ubuntu/zhijian/
├── web/                  # Caddy 固定挂载点，包含 .current、.releases/、.immutable/
├── agent-server/         # openJiuwen 后端源码、Dockerfile、docker-compose.prod.yml、Caddyfile、.env
├── supabase-selfhost/    # 自建 Supabase 编排、.env、volumes/、备份与演练脚本
├── backups/              # 本机备份及 restore-drill.latest，Agent 只读挂载到 /backups
└── publish-web.py        # Web 发布及回退脚本
```

### 运行中的 8 个 Docker 容器

Caddy、Agent 使用 `agent-server_default`，五个 Supabase 服务使用 `supabase-selfhost_default`，小智 MCP 同时接入 `agent-server_default` 与 `zhijian-net`。跨项目网络 `zhijian-net` 连接 Caddy、Agent、数据库、Auth 和 Kong。PostgREST 与 Realtime 只接入 Supabase 默认网络。

| 容器名 | 作用 |
| --- | --- |
| `zhijian-caddy` | 443/80 HTTPS 自动证书、静态前端、API/DB 反向代理、内网 `:8090` 邮件模板服务 |
| `zhijian-agent-server` | Python 3.12 + `openjiuwen==0.1.22` 后端与后台自治调度器（监听 `8000`） |
| `zhijian-sb-db` | PostgreSQL 15.8 + `pgvector` 主库 |
| `zhijian-sb-auth` | GoTrue v2.170.0 邮箱认证与 6 位 OTP 验证码服务 |
| `zhijian-sb-rest` | PostgREST v12.2.8 REST / RPC 接口 |
| `realtime-dev.supabase-realtime` | Realtime v2.34.47 WebSocket 实时推送 |
| `zhijian-sb-kong` | Kong 2.8.1 Supabase 统一 API 网关 |
| `zhijian-xiaozhi-mcp` | 知间 × 小智 MCP 桥接服务：出站连接 xiaozhi.me MCP 接入点，把知间工具暴露给小智语音助手，内存上限 256 MB。源码见 [xiaozhi-mcp](../../xiaozhi-mcp/)，2026-12-27 上线 |

### 主机安全 Agent（UCloud UHIDS）

2026-12-30 安装 UCloud 主机入侵检测 Agent。它是系统级 systemd 服务，不在 Docker 内：服务名 `uagent.service`，程序位于 `/usr/local/uagent/`，日志在 `/usr/local/uagent/log/`。只向 UCloud 内网 `100.80.80.90` 的 `9090` 与 `50239` 端口主动外连，不开放入站端口，不修改 iptables，不影响 Caddy 和各容器。单元文件限制 `CPUQuota=10%`、`MemoryMax=200M`，稳定后约占 15 MB 内存。日常检查用 `systemctl is-active uagent`，卸载执行 `sudo /usr/local/uagent/script/uagent_uninstall.sh`。

厂商安装脚本通过 HTTP 下载二进制且不校验哈希。本次安装先核对了脚本 SHA-256 再执行，并记录落盘二进制哈希；Agent 启动时上报的自签名与 `uca_base` 的落盘哈希一致。日后升级 Agent 时同样先留档再执行。

```text
ucloud-secagent-install.sh   5078edee7d3f9c9b299b22cb7c4ac4b819a749737452957a4579bda9086694e5
uca_base v1.3.19             45778b12df5fd2f9a2daee3758a37c9bcb0d5bbe591652dabed09a1bf609e449
uca_dataproxy v1.3.19        f2e49b3ce9b60cd679d272ac9746a0058424912a12c9c725fc780b345ba462fc
```

---

## 2. 域名与 Caddy

### 域名和接入路径

域名在腾讯云注册，权威 DNS 为 `crystal.ns.cloudflare.com` 和 `sid.ns.cloudflare.com`。Cloudflare 仅负责域名解析，HTTP 与 HTTPS 流量直接到达香港 Caddy。保持腾讯云的 DNS 服务器设置不变，无需在 DNSPod 重复建立记录。

| 记录 | 域名 | Cloudflare 状态 | Caddy 处理方式 |
| --- | --- | --- | --- |
| `@` | `zhijianapp.online` | 仅 DNS | 自动 HTTPS，提供 Web 静态文件与 SPA 入口 |
| `www` | `www.zhijianapp.online` | 仅 DNS | 301 跳转至主域名，保留路径和查询参数 |
| `api` | `api.zhijianapp.online` | 仅 DNS | 反向代理到 Agent，支持 SSE |
| `db` | `db.zhijianapp.online` | 仅 DNS | 反向代理到 Kong，支持 Auth、REST 与 Realtime |

### 变更和回退

- 直连时由 Caddy 提供证书、HTTPS 跳转和静态文件响应。确保源站 80/443 可达。Cloudflare 的边缘缓存、跳转规则和代理层防护不参与这四个域名的流量。
- 2026-12-14 关停主站和 `www` 的代理后，解析过渡期出现新旧地址混用。稳定后，同一大陆 Wi-Fi 跳过本机代理，按正常域名冷启动 10 次，登录框均在 15 秒内出现，中位 1.95 秒。切换前同一检查完成 6/10。该样本不代表其他运营商和移动网络。
- 如果要恢复 CDN，先核对源站证书、代理加密模式及缓存规则。仅将主站和 `www` 切到已代理，使用 `Full (strict)`，继续保持 `api` 和 `db` 直连。待解析稳定后复测登录框、主图、旧标签页懒加载与跳转。

### Caddy 缓存与路由策略（[agent-server/Caddyfile](../../agent-server/Caddyfile)）

- `/assets/*`：Vite 哈希资源从跨版本目录读取，成功响应带 `public, max-age=31536000, immutable`。缺失的哈希文件返回 `404` 和 `no-store`。非哈希资源与图标从当前版本读取，缓存 600 秒。
- 其他 SPA 路由由 Caddy 在文件不存在时回退到 `/index.html`，入口使用 `Cache-Control: no-cache`，新请求需要重新验证。
- `api` 和 `db` 反向代理设 `flush_interval -1`，验收时分别检查 SSE 流式响应和 Realtime 订阅。
- [Realtime 容量与回退](../../infra/supabase-selfhost/README.md#实时连接容量)单独管理，已初始化的租户上限为 320 个连接。第 144 号迁移将发布表从 `relationship_members` 换为 `membership_signals`。第 145 号迁移移除未使用的投票、心意卡回复和关系建议实时发布，保留原有查询。切换后通知用户刷新旧页面，旧客户端仍可按权限查询成员，但须升级才能接收新的成员通知。回退容量或网页时保持成员原表退出发布，禁止为兼容旧版重新广播成员删除主键。用两个账号实测加入、退出、双方通知、断线期间补读及恢复后推送。

---

## 3. 邮件 SMTP 与 6 位 OTP 验证码模板

- **发信服务**使用腾讯企业邮 SMTP 和 SSL 465。发送地址、名称和凭据由 `~/zhijian/supabase-selfhost/.env` 的 `SMTP_ADMIN_EMAIL`、`SMTP_SENDER_NAME`、`SMTP_USER`、`SMTP_PASS` 提供。
- **模板文件**：位于 [infra/supabase-selfhost/volumes/auth-templates](../../infra/supabase-selfhost/volumes/auth-templates)（`confirmation.html` 与 `recovery.html`），采用 Mango 6 位中文验证码样式，通过 `zhijian-caddy` 内网 `:8090` 端口提供给 `zhijian-sb-auth` 读取。
- 注册与密码重置都使用 6 位 OTP。模板可读取只证明内网服务可用，实际送达、有效期和回调分别验证。

---

## 4. 服务器网络调优（持久化）

香港服务器的 `eth0` MTU 为 1452。以下设置用于降低大包传输和拥塞引起的影响，跨网表现仍需从客户端测量。

- `/etc/sysctl.d/99-zhijian-net.conf`：`net.core.default_qdisc = fq`、`net.ipv4.tcp_congestion_control = bbr`、`net.ipv4.tcp_mtu_probing = 1`。
- `/etc/systemd/system/zhijian-net-tune.service` 在启动时配置 `fq` 队列和 TCP MSS 调整。排障时分别检查服务状态和实际接口参数。

---

## 5. 数据库自动备份

- 备份脚本：[infra/supabase-selfhost/scripts/backup-db.sh](../../infra/supabase-selfhost/scripts/backup-db.sh)
- 服务器按香港时间每日 19:30 执行脚本。默认写入 `~/zhijian/backups/`，Agent 通过只读挂载 `/backups` 读取状态。脚本先用 `pg_restore --file=/dev/null` 校验 custom archive，默认保留最新 7 份已校验归档。`BACKUP_KEEP` 可设为 2 至 9999，手动备份也计入份数。额外回退点应单独保留。
- 手动立即备份：

```bash
ssh zhijian-hk "bash ~/zhijian/supabase-selfhost/scripts/backup-db.sh"
```

备份包含认证、业务和向量数据、ACL、RLS 与 publication。全局角色配置由同版本 Supabase 镜像与环境另行初始化。脚本支持用 `BACKUP_OFFSITE_DIR` 和 `BACKUP_AGE_RECIPIENT` 写出加密副本，两项须同时配置，私钥留在恢复端。只有在独立存储上核实副本并完成异机解密恢复，才可确认异机恢复能力。当前仅有同机隔离恢复的验收依据。

在独立运维机先解密归档，再用 [隔离恢复脚本](../../infra/supabase-selfhost/scripts/restore-drill.sh) 演练。脚本启动无网络的临时容器，检查 Auth、RLS、授权、Realtime publication 和向量索引，结束后移除临时容器。Supabase 自带的 `issue_*` 事件触发器和一项 GraphQL 包装函数授权由服务栈初始化管理。保存归档时间、恢复耗时和验证结果。恢复窗口还需在隔离服务栈验证登录、Realtime 订阅与向量查询。

```bash
bash infra/supabase-selfhost/scripts/restore-drill.sh /secure/zhijian-pg-example.dump
```

设置 `RESTORE_REPORT_DIR` 后，脚本成功时生成 `restore-drill.latest`。把回执放入宿主机 `~/zhijian/backups/`，管理台分别显示最近本机归档与演练成功的归档。旧版 `personal_items.next_occurrence_id` 和新版 `next_occurrence_generated` 两列须恰有一列存在。脚本还用合成身份检查列权限、行级隔离和向量运算。备份失败或演练回执超过 30 天时脚本写入系统日志 `zhijian-backup`。看板将超过 30 小时的本机归档标为过期。

---

## 6. 日常发版与运维命令

### 发布顺序与兼容性

1. 记录当前 Web 链接目标、运行中的 Agent 镜像 ID、数据库已应用迁移和拟发布的提交。核对[迁移目录](../../supabase/migrations)与[现行结构](../architecture/README.md#数据库结构与迁移)。[101 版清单](RELEASE_101.json)仅作历史追溯。
2. 涉及数据库时，先生成并校验备份，在恢复副本中按文件名顺序演练待执行迁移。核对数据保留条件、权限、受影响 RPC 和[并发测试](../../supabase/tests/README.md)。迁移若因旧数据不满足条件而停止，先核对数据归属与迁移方案，不能跳过检查。
3. 在隔离环境验证目标镜像、网页构建和数据库组合。变更 RPC 签名、删除表或停用旧操作时，核对旧网页标签页、已分发 APK 和后台任务是否仍会调用旧接口。存在不兼容时先安排停写或维护窗口。
4. 在兼容窗口只应用尚未执行的迁移。事务成功提交后执行 `NOTIFY pgrst, 'reload schema';`，核对目标 RPC，再切换已验证的 Agent 镜像和 Web 版本。单独发布某一组件时只执行相应步骤。
5. 核对就绪检查、登录页、关键双账号流程与测试数据清理结果。记录实际版本、备份和验收边界。应用回退不会撤销数据库迁移，存在新写入时先在隔离副本核对恢复影响。

### 6.1 前端版本切换与回滚

`~/zhijian/web` 是 Caddy 的固定挂载点。发布脚本先校验上传的版本和 Vite manifest，再原子替换 `.current` 链接。所有版本的 Vite 哈希资源保存在 `.immutable/assets/`，旧标签页和回滚都能继续加载。脚本保留历史版本和哈希文件，发版时可用 `du -sh ~/zhijian/web/{.releases,.immutable}` 查看占用。

[发布脚本](../../scripts/publish-web.py)在 Linux 上为至少 1 KiB 的哈希 JS、CSS 生成更小的 gzip 副本，安装 Python `brotli` 后也生成 Brotli 副本。旧副本解压后与原文件一致才复用。Caddy 按 `Accept-Encoding` 协商并保留原文件回退。换机时运行 `python3 -m unittest discover -s scripts/tests`，用 `br`、`gzip`、`identity` 分别验收同一资源的响应、缓存头和解压内容。

**首次初始化旧站点**。仅限尚未设置 `.current` 的旧环境。当前香港站已完成初始化，日常发布直接使用下一段。首次迁移时先执行 `bootstrap legacy`，确认 `.current` 和 `.immutable/assets/` 已就位，再部署新的 Caddy 路由。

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

构建时由 [图片处理脚本](../../scripts/responsive-images.ts) 使用开发依赖 `sharp` 生成带指纹的登录主图、标志与头像缩略图。构建机应安装对应平台依赖。发布前检查移动端和高分屏的预载图与实际选图一致，保留旧资源供已打开的页面访问。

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

日常切换无需重载 Caddy。发布前用下面第一条命令记录旧目标。发布后核对新目标和入口，再从旧标签页打开尚未加载的路由。需要回退时，先确认旧版本与现有数据库、Agent 兼容，再使用记录中的发布目录名。

```powershell
ssh zhijian-hk 'readlink ~/zhijian/web/.current'
# 仅在确认回退时执行，替换为已核验的旧发布编号
# ssh zhijian-hk 'python3 ~/zhijian/publish-web.py rollback PREVIOUS_RELEASE_ID'
```

### 6.2 `agent-server` 后端发版

从与目标提交一致的构建目录生成候选镜像。前端使用 `npm ci`，后端使用 `uv sync --locked`。在隔离库和独立端口完成验证后，确保香港服务器上有同一镜像 ID、匹配的[生产编排](../../agent-server/docker-compose.prod.yml)和[切换脚本](../../agent-server/scripts/deploy-verified.sh)。记录切换前的运行镜像。

下面的命令在香港服务器上执行，`VERIFIED_IMAGE_ID` 为本轮已验证的完整镜像 ID。

```bash
cd ~/zhijian/agent-server || exit 1
docker inspect --format '{{.Image}}' zhijian-agent-server
bash scripts/deploy-verified.sh "${VERIFIED_IMAGE_ID:?请先设置已验证的镜像 ID}" || exit 1
docker inspect --format '{{.Image}}' zhijian-agent-server
```

切换脚本使用生产 Compose 项目，检查镜像、端口、网络和就绪状态。新镜像检查失败会尝试恢复上一镜像，需核对最终结果。Caddy 镜像或配置变更单独验证。依赖与测试范围以[项目工作流](../../.github/workflows/ci.yml)为准。

### 6.3 运维看板（`/admin`）

- 看板地址：`https://api.zhijianapp.online/admin`（零额外容器，直接由 `agent-server` 提供）。
- 管理接口校验 `X-Admin-Secret` 与 `ADMIN_DASHBOARD_SECRET`。正文预览默认关闭，另受 `ADMIN_ALLOW_CONTENT_PREVIEW` 与请求参数控制。内部调度入口 `/v1/internal/workers/run` 使用不同的 `X-Worker-Secret`。
- 运行总览每分钟分别读取 `/ready` 和监控快照。刷新失败时显示上一次成功时间，统计连接不可用时将相关数据标为待确认。生产 Compose 默认显示「香港生产」，可通过 `ADMIN_ENVIRONMENT_LABEL` 配置。
- 基础设施页统计单进程最近 60 秒的 Agent 业务请求，排除预检、运维和内部任务。P95 取窗口内最近 4096 个完整响应，流式回复算至结束。HTTP 错误、中途断开与流内模型错误需结合对话指标看。前端直连 PostgREST 和 Realtime 的流量不计入该数值。
- 前台 AI 每进程默认共用 8 个执行位，平台和个人队列各有 16 个常规等待位，分别由 `FOREGROUND_AI_CONCURRENCY` 和 `FOREGROUND_AI_QUEUE_LIMIT` 控制。私人助手最多等待 21 秒（`CHAT_QUEUE_WAIT_SECONDS`）。排队满 12 秒时，若本队列没有新请求取得执行位，则提前返回繁忙。其他前台任务默认等 2 秒（`FOREGROUND_AI_WAIT_SECONDS`）。队列上限或等待时间为 0 时不排队。
- `PLATFORM_CHAT_BURST_LIMIT` 允许平台聊天临时增加最多 8 个等待位，设为 0 可单独关闭。仅在个人队列无人等待、平台近期已快速保存整批新回答时启用，不增加模型并发。默认按三批分摊 21 秒，最近 8 次平台聊天都须在过去 7 秒内释放执行位且各自占用不超过 7 秒。失败、回放和取消均不计为成功。模型突然变慢仍可能超时。将该配置设为 0、聊天等待改回 12 秒可恢复原排队策略。
- 监控的 `queue_limit` 是含临时位置的总上限，默认 40。`burst_queued` 是进入临时位置的累计请求数，`reserved` 是已获分配、尚未开始执行的数量。峰值、拒绝及超时数在进程重启后重置。增加进程会同步扩大总预算，调整前先检查模型配额、实际耗时和数据库连接余量。
- 管理台分别显示远程认证和前台 AI 实际排队的 P95，按进程保留近一小时各自最近 4096 个样本。认证计入重试，不含缓存命中和合并等待者。排队包括等待超时，跳过直接获准、立即拒绝和取消。无样本时显示“暂无样本”。模型生成和提交耗时另计。
- 134 起，`worker_due()` 约每 40 秒检查全部任务，其间仅查询 `memory_worker_due()` 的共享提取和向量标记。空闲间隔约 10 秒，有任务时约 2 秒。检查失败后等待 40 秒再试。提取或向量处理抛出异常时，只延迟失败的通道。任务自身的租约与重试限制保持有效。
- 迁移 135 后，[队列监听器](../../agent-server/app/workers/memory_wake.py)通过 `DATABASE_URL` 独占一个 PostgreSQL 会话，应用名为 `zhijian-memory-wake`。数据库支持直连且启用后台任务时，`MEMORY_WAKE_ENABLED` 默认开启。使用事务连接池时设为 `false` 并重建 Agent，继续按原周期轮询。监听不可用不会阻断启动。失联后按 2 至 60 秒间隔退避重连，重新订阅后检查积压。每分钟检查一次连接。通知仅打断空闲等待。每 250 毫秒新到至少 5 条通知时，调度器继续为密集写入让出时间，累计最多 3 秒且不推迟原定轮询。
- `/v1/admin/overview` 的 `scheduler.memoryWake` 报告当前监听状态及进程累计通知、提前检查和断开或连接失败次数。管理台显示监听状态和前两项计数。一次事务可合并通知，忙时通知由正常扫描覆盖，重连也能触发提前检查。通知数不等于任务数。持续显示仅定时轮询时，核对后台开关、直连配置、迁移 135 触发器和监听会话。通知队列使用率达到 50% 后跳过新提示，排查长事务并核对到期任务等待时间。
- [向量请求统计](../../agent-server/app/embedding.py)见管理台及 `/v1/admin/overview` 的 `embeddingCalls`。观察近 60 秒的 `requestsLast60s` 和 `rateLimitedLast60s` 以及启动以来的请求、429、重试、冷却拦截和失败次数。每个 Agent 进程独立计数，重启归零。请求数包含重试，冷却拦截单列。文档请求平均条数为 `documents / (requests - queries)`，仅在分母大于零时计算。队列确认次数不能代替请求数。
- 遇到 429 时，同一嵌入实例按服务端提示冷却，缺省 0.5 秒。查询失败可回退到授权范围内的词法检索。文档请求遇到短时限流、408、5xx 或连接失败最多再试一次。提示超过 1 秒、客户端超时或无效向量不立即重试。重试排队和冷却合计最多 2 秒，发出后的网络超时另计。失败时不确认向量变更，等待租约到期后重领。排障时同时核对共享任务到期至领取、记忆生成至向量入库的耗时和最老到期任务等待时间。
- 136 起，仅后台服务角色可调用 `process_shared_extraction()`。一次事务处理一条共享事实，或跳过一页失效事件。返回 `done`、`failed`、`skipped` 或空值。每满三次暂停约 15 毫秒，单轮仍受 45 秒预算限制。数据异常由数据库回滚部分写入并记入原有重试流程。锁或连接异常由调度器退避，避免直接重放结果未知的写请求。
- 137 起，`claim_vector_changes` 和 `verify_confirmed_memory_versions` 各自在当前语句内使用 `private.valid_vector_roots`。同批重复来源只解析一次当前授权，每条来源分别核对版本和快照。不同表的同一 ID 分别处理。领取后的授权结果不带入写回，写回仍先取得共享锁。同一事务再次调用也要重新检查。独立的共享文本入口继续执行授权校验。
- 138 起，`memory_consent_after` 在原事务锁内分批处理直接关联和授权快照失配的记忆。`private.invalidate_consent_memories` 仅供内部使用。上下文按类型和 ID 去重，已禁用的节点仍继续向下遍历。审计、比较依赖、剩余来源重排、向量删除和清理任务仍在原事务中触发。重度账号撤权期间，其他账号的聊天和向量校验仍可能短暂等待。
- 139 起，`personal_memory_state` 仅在 `p_count` 为真时调用 `private.personal_portrait_count`。对个人事项和私密笔记逐条检查版本、删除、授权起点和屏蔽状态后，才按同一账号、来源表、空间和遗忘版本复用当前授权。新加来源级权限条件时，须同步复核分组条件并对照 `memory_unit_valid` 回归。含比较依赖的画像每批最多 64 条，使用 `private.valid_vector_roots` 复核。授权结果不跨查询保留。
- 140 起，广场发帖与评论分别限制为每人每 60 秒 2 帖和 5 评。同一账号同类请求串行，不同账号仍可并行。同一帖的互动计数继续受帖子行锁保护。检查并发行为可运行 [PostgreSQL 并发测试](../../scripts/test-p4-postgres.mjs)。
- 141 起，私人助手区分日常和长回顾请求，详见[历史窗口](../architecture/README.md#私人助手的长会话)。镜像须包含校验通过的 `cl100k_base` 词表。离线验收要验证首次加载、实际发往模型的内容和早期来源失效处理。管理台 `chatTimings` 区分模型首次输出、用户收到正文和整轮耗时，含可撤权历史的正文会等提交成功后交付。
- 143 起，票据仅适用于当前单进程部署。重启后需重新连接。扩为多进程前须解决票据和排队状态的进程归属。不得记录密钥、请求体或加密票据。验证个人账号隔离、过期、断开、排队取消、模型失败无自动切换和旧客户端平台聊天。升级 SDK 时须重新校验发送给模型的历史内容和密钥不进入共享连接池。
- 142 起，先迁移数据库并确认 PostgREST 已刷新，再发布服务和网页。用登录账号核对 `export_personal_memory_page` 的多页结果，用服务角色检查 `prune_chat_backlog`。观察到期未完成的注销请求、历史表清理耗时和停用消息积压。详见[数据导出、删除与回收](../architecture/README.md#数据导出删除与回收)。
- 147 先升级数据库，确认 PostgREST 能识别 `prune_retention_backlog`，再切换 Agent。回退时先恢复旧 Agent。该 RPC 只允许服务角色调用，执行会提交符合原保留条件的数据清理。验收用恢复库或隔离库模拟过期、锁定和重试，核查运行中的任务、保留期边界、聊天重放键与授权游标。定时维护结果中的 `extra_retention_changes` 仅统计追加批次的变更次数。同一行清除令牌后又被删除会计两次。返回 0 也可能有锁定的记录，排查时同时查看最老到期记录和下一轮的剩余量。
- 管理台概览按表合并业务计数。趋势图按北京时间的自然日汇总，覆盖今天和此前 6、13 或 29 天，空日补零。业务概览的最近 7 天和 24 小时仍使用滚动窗口。备忘搜索的纯汉字关键词使用 `LIKE`，其他关键词继续使用 `ILIKE`，保留转义、账号过滤和分页游标。
- 有效同意记录按每位相关成员查找一次，此优化也适用于其他调用同一来源授权函数的路径。调整授权规则时，请同时检查单条与批量校验，运行 `query-efficiency.test.ts` 和 `memory-queue-work.test.ts`，覆盖共享依赖、过期版本、撤权、重复来源与私有函数权限。
- 人工导入或修复依赖时，先检查提案与约定之间的引用方向。若协商结果引用过某条记忆，再将协商结果挂回该记忆的来源，授权校验会在记忆和协商上下文间递归，可能耗尽数据库调用栈。比较依赖内部的环检测无法覆盖这种跨表回路。
- `private.memory_outbox_sweep` 在扫描期间保存一个游标，正常扫到本轮末尾后删除。扫描进度和授权有效性分开判断。领取、读取上下文及提交时仍独立复核。上线时补充扫描每 60 分钟检查至多 32 条待处理记录，任务领取单独按到期状态调度。若记录长期延后，补充扫描可能跨多个周期。排查积压时需同时看待处理数量和最早等待时间，单次维护耗时无法代表整批完成时间。
- 到期向量变更只统计已到 `available_at` 的记录，等待时长自可领取时间起算。无完整读取权限时显示不可用。旧版应用撤回前保持 128 和 129 的只读接口可用，避免已打开的新版页面失去数据源。
- 看板提示当前前台 AI 排队，以及 PostgreSQL 客户端连接占用达到扣除超级用户预留后上限的 85% 的情况。活跃连接统计排除本次监控查询，同时显示等锁数量。
- 资源使用率达到 85%、备份超过 30 小时或调度心跳和队列等待达到两个调度间隔时进入关注清单。模型失败率在近一小时至少记录 10 次调用、至少失败 3 次且失败率达到 10% 时提示。DeepSeek 余额单独显示，数据通常缓存 5 分钟。
- 任务页默认显示待处理和失败任务。预览只读取数据，实际执行单独确认。记忆与向量任务也会处理已到期的账号注销。用户、空间、记忆及业务趋势可在业务数据区查看。

### 6.4 线上健康与直连验收

- `/health` 反映 Agent 进程存活，同时返回配置摘要。
- `/ready` 同时探测 Supabase Auth、PostgREST 的实际表读取，以及使用 `MEMORY_VECTOR_BACKEND=pgvector` 时的向量库。依赖不可用返回 `503` 和分项状态，单项超时 2 秒，进程内复用检查结果 5 秒。模型和 Embedding 配置可在 `/health` 查看。
- 生产 Compose 用 `/ready` 标记 Agent 容器健康。Caddy 随容器启动，可继续提供前端和邮件模板。
- **排障注意**：
  - 若 `agent-server` 启动瞬间因 PostgreSQL 短暂抖动导致 `DualDomainMemoryService.initialize()` 失败，`/ready` 的 `pgvector` 会保持 `unavailable`（容器标记 `unhealthy`）而非静默放行，确认数据库恢复后执行 `docker compose -f docker-compose.prod.yml restart agent-server` 即可恢复。
  - 后端 Supabase HTTP 桥接层采用 **fail-closed 重试策略**：仅对 `GET/HEAD` 与显式只读白名单 RPC 允许发送后重试；对带副作用的写 RPC，仅在建立连接前失败（`ConnectError`/`ConnectTimeout`/`PoolTimeout`）时重试，发送后若遇超时或 `502/503/504` 不重放，直接返回 `502 UPSTREAM_WRITE_UNCERTAIN` 避免重复写入。
  - `HTTP 200` 只能证明收到响应头。应同时验证浏览器能显示登录框、主图和样式，必要时记录 DNS 结果、握手、首字节及下载完成时间。测试本机开启 VPN 时，单独记录测试流量实际走的出口。

```powershell
# 在 Windows 上使用系统 DNS，检查主站、www、api、db 的实际地址
foreach ($name in 'zhijianapp.online','www.zhijianapp.online','api.zhijianapp.online','db.zhijianapp.online') {
  Resolve-DnsName -Name $name -Type A -DnsOnly | Select-Object Name, IPAddress, TTL
}
# 只对本次请求跳过 HTTP 代理，不改系统配置。预期主站 200，www 301 跳回主站
curl.exe -q --noproxy '*' --max-time 15 -sS -D - -o NUL https://zhijianapp.online/
curl.exe -q --noproxy '*' --max-time 15 -sS -D - -o NUL https://www.zhijianapp.online/
# agent-server 健康检查
curl.exe -q --noproxy '*' --max-time 15 -sS https://api.zhijianapp.online/health
curl.exe -q --noproxy '*' --max-time 15 -si https://api.zhijianapp.online/ready
# 自建 Supabase Auth 健康检查
curl.exe -q --noproxy '*' --max-time 15 -sS https://db.zhijianapp.online/auth/v1/health
# 服务器容器与资源状态
ssh zhijian-hk "free -h && df -h / && systemctl is-active uagent && docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'"
```

**验收范围。** 主站和 `www` 应解析到预期源站，响应中不应出现 Cloudflare 代理标记。解析切换期间按实际连接地址单独统计。页面加载成功后，用专用测试账号检查空间成员与笔记隔离、同意后撤权、旧请求重放、约定确认、流式回复、断线重连和实时提醒。退出时先清理测试业务数据，再删除测试账号，并核对残留。Android 验收见[设备检查](ANDROID_APK.md#设备验收)。
