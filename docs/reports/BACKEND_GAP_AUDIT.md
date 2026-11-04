# 前后端差异审计：前端已做、后端未实现/未接通清单

> 文档整理注（2026-11-04）：本文保留原日期的观察、决策和验证状态，不代表当前部署状态。当前代码结构见[项目架构](../architecture/README.md)，全部文档见[文档导航](../README.md)。

> **进度更新：2026-10-22。** 原审计描述及数量保留为历史基线；以下勾选与各项“进度”说明为本轮处理结果。云端结论依据本轮已完成的部署验证，不代表持续监控。详细规则及验证记录见 [自动回顾概况](../operations/AUTO_REVIEW_SCHEDULE.md)。原文中的旧行号可能已随代码修改偏移。
> **进度更新：2026-10-23。** 按东京环境（`between_project_tokyo`，项目 `zhijian-tokyo-test`）验收结果更新 B-03、C-06、A-15 及 E 类若干项；孟买项目已删除，新加坡项目保留对比。验收记录见 [东京测试环境](../operations/TOKYO_TEST.md)。
> **进度更新：2026-10-24。** 完成找回密码（A-07）、移除协商 shared_tasks（A-18）、部署公网邀请链接（Cloudflare Pages）、协商流程优化（自动生成/调整流程/版本历史/去除冗余按钮）、AI 提示词 Mango 化。C-02 按用户决策不做旧数据兼容。

- 审计对象：**new 版本**，前端 `between_project_new/src` ↔ 后端 `between_project_new/supabase`（10 个迁移、7 个 Edge Function、`_shared/*`、`setup/review-cron.sql`、`config.toml`、`.env.example`）
- 方法：逐表逐列核对前端 `.from()`/`insert`/`update`/`delete` 与 `invoke()`/`rpc()` 调用，对照迁移中的表结构、RLS、授权与函数体；所有结论均给出 `文件:行号` 证据
- 不使用旧目录 `between_project` 的代码或文档作为依据
- 结论口径：
  - **A 类**＝前端有入口/界面，后端没有对应能力
  - **B 类**＝前端就绪，后端代码存在但默认不可用（需运维/部署配置）
  - **C 类**＝契约/一致性问题，会导致功能实际坏掉（真 bug）
  - **D 类**＝低优先级细节（体验/健壮性）
  - **E 类**＝反向清单（后端有、前端没接），供决策参考

---

## 拆分文件（按可执行性分组）

| 文件 | 内容 | 适用角色 |
|---|---|---|
| `P0-必修问题.md` | 用户可直接感知的功能性 bug（C-01、A-16、A-17） | 前端/后端开发 |
| `P1-运维与部署配置.md` | 自动回顾与 AI 能力的上线前置条件 + 数据可见性/健壮性修复（B-01~B-04、C-02、C-04、C-06） | 部署/运维 + 开发 |
| `P2-产品决策与占位能力.md` | 需要产品决策的占位能力、账号生命周期、本地化功能与体验优化（A-01~A-13、A-15、A-18、D-01~D-03） | 产品/设计 + 开发 |

---

## 摘要

| 分类 | 数量 | 代表问题 |
|---|---|---|
| A 前端有、后端无 | 18 | 留言/心里话、已读回执、关系建议、账号注销、邮票选择、头像契约 |
| B 后端存在但默认不可用 | 4 | 自动回顾 fail-closed、vault/worker 密钥未文档化、模型密钥 |
| C 真 bug / 契约不一致 | 6 | 头像 `max(5)` vs 8 张图、手动整理入口消失、邀请不可撤销、共享任务语义 |
| D 低优先级细节 | 3 | 轻约定未订阅、协商状态弱类型、realtime 无行过滤 |
| E 反向（后端有、前端未接） | 5 | `private-insights`、`set_ai_permission`、`profiles`、`audit_events`、`includeNotes` |

> 注意：A 类里多数是产品**有意占位**（界面自己写了"尚未开放/尚未接通"）；C 类是需要先修的实现问题。

---

## 勾选清单

### P0 必修（用户可感知的功能性 bug）

- [x] **C-01** 【已修复】头像上限跟随素材目录，8 张均可保存；非法头像仅回退头像，不覆盖昵称。
- [x] **A-16** 【已修复】新增成员专用邀请元数据查询，刷新后可查看最近 10 条状态并撤销未使用邀请；不持久化邀请令牌。
- [x] **A-17** 【已下线】云端删除 `private-insights`；013 迁移删除 `set_ai_permission` / `save_insight_admin`，清理前端旧引用，保留历史数据读取、导出及删除。---人工审核：该功能已关闭，禁止用户主动立即整理，所以可以删掉接口。

本轮 P0：55 项功能测试、4 项手机/桌面模拟后端浏览器测试通过，typecheck、lint、边缘函数类型检查通过。013 迁移已应用云端；未以模拟测试替代真实双账号验收。详见 [P0 完成记录](../archive/2026-10/P0-必修问题.md)。

### P1 运维与部署配置

- [x] **B-01** 【当前项目已解决】已安装每分钟调度，配置并部署 worker，`review_runtime.ready = true`；实际 cron 调用返回 HTTP 200。
- [x] **B-02** 【已完成】`.env.example` 已补齐全部密钥说明：LLM 配置（DeepSeek/OpenAI）、`REVIEW_WORKER_SECRET` 生成与 Vault 写入步骤、`APP_ORIGIN` CORS 白名单、`VITE_PUBLIC_WEB_URL` 公网地址。
- [x] **B-03** 【东京已验收】`DEEPSEEK_API_KEY`/`DEEPSEEK_MODEL`/`LLM_PROVIDER`/`APP_ORIGIN` 已配置且摘要与新加坡逐项核对一致（模型 deepseek-flash）；已完成一次真实 DeepSeek 自动回顾端到端验收（cron→worker→模型→保存，done=1）。助手聊天与协商生成的真实模型调用未单独复测，如需完整验收可各测一次。
- [ ] **B-04** 【影响已解释，提示优化待办】每日共用额度与手动请求节流仍在；前端有错误提示，“静默限流”表述不准确。--- 人工审核：该功能会影响什么？详见 B-04 进度说明。
- [x] **C-02** 【已关闭·用户决策】开发阶段不做旧数据兼容性处理；旧 `private_insights` 数据直接删除即可。固定周期迁移保留权限版本与已完成来信。
- [x] **C-04** 【已修复】`useNotes` 查询加 UUID 格式校验（无效 id 不发请求），Notes 组件对无效 id 显示「空间不存在或链接无效」+ 返回链接。
- [x] **C-06** 【呈现已区分】约定页重构：轻约定显示「你 / 对方」各自确认状态的胶囊，共享任务显示全局状态胶囊（进行中/已完成），两种语义在视觉与文案上明确分开，并保留「关于完成状态」说明卡。底层「一人勾选即全局生效」的共享任务语义仍由 A-18 单独跟踪。

### P2 产品决策 / P3 可延后

- [x] **A-01** 【已实现·迁移020】心里话（message）卡片：`relationship_wish_cards` 新增 `kind` 列（invitation/message）；send 支持 kind 参数；留言状态恒为 sent（无接受/拒绝流程），reply/complete 对 message 返回 FORBIDDEN，withdraw 对两者可用；前端启用心里话路径（words 模板明信片），列表区分「心里话/邀请」标签，心里话不进「我们的约定」、不计入「待你回应」角标。已读回执（A-02）与留言回复（A-03）仍为后续待办。
- [x] **A-02** 【已实现·迁移021·不含已读回执】心里话卡片下方可回复一句（`wish_card_replies` 表 + `respond` 动作）；双方都可参与轻量往来，回复以对话气泡形式显示在卡片下方。已读回执按用户决策不做（避免「明明看了为什么不回」的社交压力）。
- [x] **A-03** 【已实现·迁移021】「换个时间」闭环：接收方点击后可附一句调整想法（如「周日下午怎么样？」），写入回复线程；发送方在卡片上看到对方的想法后，点「调整邀请」直接更新邀请内容并重新发出（`repropose` 动作，状态 revise→sent），对方再接受。不再需要作废重发。
- [ ] **A-04** 关系建议（跨用户建议）无 scope/表/函数
- [x] **A-05** 【已关闭·用户决策】协商授权采用「提交即授权」：界面明示"狗猫会用这段文字整理共同建议"，点击提交即为同意，无需全局开关或逐次确认。设置页的占位 disabled 开关已删除。
- [ ] **A-06** 账号注销无自服务实现（只删私人数据，不删 `auth.users`）
- [x] **A-07** 【已实现】找回密码走 `resetPasswordForEmail` + 邮件 OTP：`/reset` 页面与注册页同版式（邮箱 / 重设密码 / 验证码 + 发送按钮 / 立即重置），验证成功后自动登录并进入空间；登录页「忘记密码？」入口已接通。邮件模板（`{{ .Token }}`）由用户在 Supabase 后台配置。
- [ ] **A-08** 邮票 `selectedStampId` 仅注释预留
- [x] **A-09** 关系空间配色仅本机 localStorage。---用户决策：仅本机即可，不存后端。
- [x] **A-10** 夜间模式仅本机 localStorage。---用户决策：仅本机即可，不存后端。
- [x] **A-11** 欢迎卡片"不再提示"仅本机 localStorage。---用户决策：仅本机即可，不存后端。
- [x] **A-12** 第一封信为硬编码文案 + 合成记录。---用户决策：专门这么设计的，安装当天的欢迎信。
- [ ] **A-13** 提醒/屏蔽提醒无通知体系
- [x] **A-15** 【已解决·昵称】014 迁移回填存量昵称并放宽 RLS（关系成员可互读 `display_name`）；资料保存时同步写 `profiles`，东京 016 迁移进一步做原子同步；心意卡落款显示发送方昵称。头像仍在 `user_metadata`（`profiles` 无 avatar 列），如需向对方展示头像需再扩展。
- [x] **A-18** 【已解决·迁移018】协商达成一致后不再自动生成 `shared_tasks`；约定页改为展示「完成了关于XX的协商」信息条目（无复选框），完整内容在协商回看中查看。后端 `insert into shared_tasks` 已从 vote 处理器移除，存量数据已清理。AI 提示词同步改为不生成安排清单，聚焦折中方向。
- [ ] **D-01** 轻约定变更未订阅，靠 15 秒轮询
- [ ] **D-02** 协商状态 `z.string()` 弱类型，新状态会原文渲染
- [ ] **D-03** 协商 realtime 频道无行过滤，存在无关刷新

### 本轮新增并已完成的自动回顾事项

- [x] 最近生活固定每 7 天、情绪回顾固定每 5 天；前后端同步移除自由频率参数，界面保留开关与下一封信预计日期。
- [x] 修复设置页权限读取失败：云端旧 3 天数据与前端 5/7 天校验不一致；已执行 011 迁移并核实周期数据。
- [x] 完整周期回顾：上一封仍可访问的回顾＋本周期新增/更新的全部记录，取消 20 条与 1500 字截断；长内容分批整理，无新内容跳过。
- [x] 待办、随记、情绪海新建及修改正文统一 520 字，前后端校验并显示字数；保留历史长记录，不静默截断。
- [x] 应用 012 迁移并部署新版 worker，接通专用密钥、Vault 和每分钟 cron；用户授权开关不代为开启。
- [x] 系统提示词结构化：七段中文规则，区分生活/情绪、内部摘要/最终来信；已部署 worker v4，读取确认 `ACTIVE`。
- [x] 文档与验证记录：更新 `AUTO_REVIEW_SCHEDULE.md`；本轮功能测试 52 项通过，提示词优化后边缘函数模拟测试 6 项通过，边缘函数类型检查通过。真实模型来信质量尚未验收。

---

## A. 前端有入口/界面，后端没有对应能力

### A-01 「心里话/留言」卡片

- 前端：卡片类型选择页有两个模板（小邀请 / 心里话），预览、正文编辑都在，但留言路径被禁用。
  - `src/features/cards/page.tsx:304` 「留言、已读和回复功能尚未接通，这段话不会发送或生成约定。」
  - `src/features/cards/page.tsx:318` 提交处 `if (!invite) return;`
  - `src/features/cards/page.tsx:382` 按钮文案「送出心里话 · 暂未开放」
  - `src/features/cards/postcard.tsx:26` 注释：「邀请的时间和地点由发送方写在正文里（后端只保存一段共享正文）」
- 后端：`relationship_wish_cards` 只有 `id/relationship_id/sender_id/recipient_id/public_content/status/created_at/updated_at`，**没有 kind / message 字段**；`wish_card_action` 只有 `send/reply/withdraw/complete`（`supabase/migrations/202610180006_wish_cards.sql:2-11`、`:35-77`）
- 性质：设计上占位（后端不支持留言语义，尤其是"接受/婉拒"式状态机不适合留言）

### A-02 已读回执

- 前端：「已读」在文案中被明确列为未接通（`src/features/cards/page.tsx:304`）；现有"待回应"只能由 `status='sent'` 推导（`src/features/cards/page.tsx:39-41`、`src/features/spaces/summary.ts:31-36`）
- 后端：无 `read_at/read_by` 列，无 read 动作（`202610180006_wish_cards.sql:2-11`、`:35-77`）
- 性质：设计上占位（状态推导出的"待回应"角标本身是有后端支撑的）

### A-03 「换个安排」之后的回复 / 调整方案

- 前端：卡片进入 `status='revise'` 后没有任何动作按钮，只能重新发邀请或转协商
  - `src/features/cards/page.tsx:189-191` 「可重新发送邀请或发起商量。直接回复调整方案暂未开放。」
- 后端：`wish_card_action` 无 revise-response 动作（`202610180006_wish_cards.sql:35-77`）
- 性质：真缺口（对话闭环断了）

### A-04 关系建议（向另一方提供建议）

- 前端：开关存在但永久禁用，并有说明文案
  - `src/features/auth/ai-settings.tsx:135` 「向另一方提供建议 · 尚未开放」
  - `src/features/auth/ai-settings.tsx:185` 「关系建议目前尚未开放。开放后首次开启只需确认一次……接收方可以屏蔽提醒。」
  - `src/features/notes/page.tsx:58` 「私人分析 已开启/未开启 · 给对方建议 尚未开放」
- 后端：`ai_permissions.scope` 只有 `memo/emotion`；无相关表、无 Edge Function；测试显式拒绝 `'relationship'`
  - `202610190008_private_insights.sql:3`
  - `src/test/database.test.ts:224`
- 性质：设计上占位（跨用户建议是最敏感功能，后端确实没有）

### A-05 协商时的常驻授权（"协商时自动使用我的摘要"）

- 前端：`src/features/auth/ai-settings.tsx:146-161`，第二个 disabled 开关：「尚未开放 · 现在改为每个议题单独确认，授权只对当前版本有效」
- 后端：只有每个议题的 `consent_version` 一次性授权（`202610170003_negotiation.sql:31`），没有账号级协商授权维度
- 性质：设计上占位（且有替代方案）

### A-06 账号注销

- 前端：`src/features/auth/privacy.tsx:162` 「账号注销与投诉：请联系本部署运营者。部署前需在隐私文档配置联系渠道。」
- 后端：只有 `privacy` 边缘函数的 `erase-private`（`supabase/functions/privacy/index.ts:4`）→ `erase_private_data()`，**不删除 `auth.users` 行**
- 性质：真缺口（自服务注销缺失）

### A-07 找回 / 修改密码

> **进度：已实现。** `/reset` 路由 + `PasswordReset` 组件：`resetPasswordForEmail` 发送 recovery 验证码（邮件模板用 `{{ .Token }}`，用户已在后台配置），`verifyOtp(type:"recovery")` 验证后 `updateUser` 写入新密码，成功即登录并跳转空间。冷却 60 秒与注册一致。以下为历史审计。

- 前端：`src/features/auth/pages.tsx:114` 点击只弹「密码找回暂未开放，请联系本部署运营者处理。」
- 后端：全项目无 `resetPasswordForEmail`，无邮件模板/回调路由配置
- 性质：真缺口

### A-08 邮票选择（`selectedStampId`）

- 前端：只按 FNV hash 从素材组里选，`selectedId` 是预留 prop 但**从未传入**
  - `src/components/brand/letter-stamp.tsx:4` 「后续后端只需保存 selectedStampId（可选），让发送时永久固定。」
  - `src/components/brand/letter-stamp.tsx:40-45`
  - `src/features/cards/postcard.tsx:74` 只传 `stableId`
- 后端：没有任何 stamp 列/枚举
- 性质：明确预留（前端注释已说明）

### A-09 每个关系空间的配色

- 前端：仅 `localStorage['between-theme:<user>:<id>']`，界面自己写了「空间配色 · 仅保存于当前账号的此设备」（`src/features/spaces/theme.ts:33-55`、`src/features/spaces/settings.tsx:60`）
- 后端：`relationships` 无 theme/color 列（`202610170001_core.sql:11-18`）
- 性质：单机假实现（换设备丢失，对方也看不到）

### A-10 夜间模式外观

- 前端：仅 `localStorage['zhijian-appearance']`（`src/features/auth/appearance.tsx:29-32`，启动时 `restoreAppearance()`）
- 后端：无 appearance/settings 表
- 性质：单机假实现

### A-11 欢迎建议卡片的"不再提示"

- 前端：`localStorage['zhijian-welcome-suggestion-<user>']`（`src/features/memo/page.tsx:14-20`）
- 后端：无"已忽略提示"状态
- 备注：同一卡片里的「加入待办」是**真实写入** `personal_items`（`src/features/memo/page.tsx:67-72`）
- 性质：单机假实现

### A-12 「狗猫的第一封信」

- 前端：文案为硬编码常量，往期来信里插入合成条目「来自狗猫 · 初次见面」，日期先 localStorage 后 `auth.users.created_at`
  - `src/features/reviews/pages.tsx:97-111`（硬编码 `welcomeLetters`，注释：「固定的产品欢迎来信，不是 AI 回顾，不上传私人笔记，也不会写入个人回顾表。」）
  - `src/features/reviews/pages.tsx:128`、`:150-166`、`:296-301`
- 后端：无 first_letter / joined 记录，`personal_reviews` 里不会有这封信
- 性质：前端自造（部分日期由 auth 数据兜底）

### A-13 提醒 / 屏蔽提醒

- 前端：只在文案里承诺未来能力（`src/features/auth/ai-settings.tsx:185`）
- 后端：无通知表、无通知开关、无推送通道
- 性质：设计上占位

### A-14 头像数量与索引契约（真 bug，见 C-01）

> **进度：已修复。** 以下为历史审计；现上限随 `avatarCatalog.length` 变化。

- 前端素材 8 张（`src/features/auth/avatar-catalog.ts:2-11`），但 zod 上限 5（`src/features/auth/profile.tsx:10`）

### A-15 个人资料（昵称 + 头像）的存储位置

> **进度：已解决（昵称部分）。** 014 迁移回填存量 `display_name`、放宽 RLS 允许关系成员互读；资料保存同步写 `profiles`，东京 016 迁移做原子同步；心意卡落款使用发送方昵称。头像仍在 `user_metadata`（`profiles` 无 avatar 列）。以下为历史审计。

- 前端：写进 `auth.users.user_metadata.zhijian_profile`，服务端零校验
  - `src/features/auth/profile.tsx:16`（读取）、`:35`（`auth.updateUser({data:{zhijian_profile:next}})`）
- 后端：`public.profiles(id, display_name, created_at)` 表存在且有 RLS/授权，但**前端从未读写**，也没有 `handle_new_user` 触发器（`202610170001_core.sql:6-10`、`:142-146`）
- 后果：关系空间内看不到对方昵称/头像（界面只用图标），导出也不含资料
- 性质：契约错位

### A-16 已发出邀请的管理

> **进度：已修复。** `list_relationship_invites` 仅向当前有效成员提供最近 10 条元数据；底表仍 deny-all。刷新后可查看状态和撤销，原链接仅生成时显示。以下为历史审计。

- 前端：邀请链接只存在组件 state，刷新即丢；撤销按钮只在本次生成的链接存在时出现
  - `src/features/spaces/invite.tsx:9`、`:37-72`
- 后端：`relationship_invites` 对客户端"deny all"（`202610170001_core.sql:163`，注释明确「Deny all four operations」），所以无法列出/撤销历史邀请，只能重新生成（会撤销旧的）
- 性质：真缺口（"创建新邀请会撤销旧链接"这句只能靠重新生成实现）

### A-17 手动"立即整理 / 私人分析"

> **进度：已按人工审核下线。** 旧云端函数已删除，013 迁移移除两项手动 RPC，运行时代码及旧文案已清理。历史迁移与验证接口不存在的测试仍保留名称，旧结果保留原读取/导出/删除规则。以下为原审计事实。

- 前端：已无任何触发入口；`private-insights` 边缘函数与 `set_ai_permission` RPC 无人调用，只剩一处失效的缓存键
  - `src/features/insights/service.ts:12` 清理 `['private-insights']` 键（该 queryKey 已不存在）
  - `src/features/auth/ai-settings.tsx:124-127` 仍写「此前的手动授权不会自动转为定时授权。」
- 后端：`private_insights` 写路径只属于 `save_insight_admin`（service_role），由 `private-insights` 边缘函数调用（`202610190008_private_insights.sql:39-52`、`supabase/functions/private-insights/index.ts:25`）
- 后果：**只能等自动回顾**，用户无法"现在整理一次"；日历里的"此前的私人整理"只能来自旧数据
- 性质：功能被删/接口成孤儿（HIGH）

### A-18 共享任务的"我的完成标记"

- 前端：复选框 aria-label 是「标记自己的完成状态」，`mine` 直接等于全局状态
  - `src/features/cards/agreement-page.tsx:76-77`、`:214-218`、`:235-236`
  - `src/features/cards/agreements.tsx:94` 「我已完成」
- 后端：`shared_tasks` 只有一个全局 `status`，写入点唯一（`update public.shared_tasks set status=…`）
  - `202610170001_core.sql:109-119`、`202610170003_negotiation.sql:13-17`
- 备注：UI 在细节文案里承认了「已完成（共享任务状态）」「状态以双方确认规则为准」，但一人勾选对双方生效
- 性质：语义不一致（轻约定是双人标记，共享任务不是）

---

## B. 前端就绪、后端默认不可用（需运维/部署配置）

### B-01 自动回顾整条链路 fail-closed

> **进度：当前项目已解决。** 已完成调度器、worker、Vault 配置，确认 `ready=true`、cron 执行成功且 HTTP 200。新环境仍需部署配置，默认 fail-closed 保护保留。下述为原始未配置状态；当前频率选择已移除。

- `review_runtime.ready` 默认 `false`，未安装调度器时启用开关直接抛错
  - `202610190010_review_runtime.sql:4-6`（默认 false）、`:13-15`（`raise exception 'SCHEDULER_UNAVAILABLE'`）
  - `supabase/setup/review-cron.sql:1`（「Hosted-only setup」）、`:16`（`cron.schedule`）、`:17`（`set ready=true`）
  - 测试：`src/test/review-schedule.test.ts:15-16` 断言默认 `ready:false`
- 前端表现：`src/features/auth/ai-settings.tsx:46` 「自动回顾暂不可用，记录和日历仍可使用。」；开关与频率选择被禁用；`src/features/insights/service.ts:12` 抛「自动回顾服务尚未就绪。」
- 影响：plain deploy 下 `review_jobs`/`personal_reviews` 永远为空

### B-02 调度器就绪 ≠ 密钥就绪

> **进度：配置已完成，模板说明待补。** 当前项目的三个配置项均已设置并通过实际调度验证；部署过程已记录于 `AUTO_REVIEW_SCHEDULE.md`。`.env.example` 仍缺 worker 密钥说明，故整项保持未勾选。

- vault 需要 `review_worker_url` / `review_worker_secret`，否则每 tick 抛 `SCHEDULER_NOT_CONFIGURED`（`supabase/setup/review-cron.sql:8-10`）
- worker 需要 `REVIEW_WORKER_SECRET`，否则 503（`supabase/functions/review-worker/index.ts:11-12`）
- 这些名字在 `between_project_new/.env.example` 里**完全没有出现**（只写了 `OPENAI_API_KEY/OPENAI_MODEL/APP_ORIGIN/LLM_PROVIDER/DEEPSEEK_*`）
- 前端却会显示"下次回顾时间"（`src/features/auth/ai-settings.tsx:119-123`），可能出现"有时间但永不触发"

### B-03 模型密钥未配置则全部 AI 能力不可用

> **进度：东京已验收。** 密钥配置与新加坡逐项核对一致，完成一次真实 DeepSeek 自动回顾端到端验收（done=1）；助手聊天与协商生成的真实模型调用未单独复测。以下为原始未配置状态的审计。

- `OPENAI_API_KEY` + `OPENAI_MODEL`（或 `DEEPSEEK_*`）+ `APP_ORIGIN`
  - `supabase/functions/_shared/llm.ts:38-40`（缺则 503 `MODEL_NOT_CONFIGURED`）
  - `supabase/functions/_shared/http.ts:19`（错误文案「服务端尚未配置模型」）、`:28`（CORS 依赖 `APP_ORIGIN`，默认 `http://127.0.0.1:5173`）
- 影响：私人助手、协商生成建议、自动回顾全部报错

### B-04 预算限额前端不再提示

> **进度：已解释影响，尚未修改限额或提示。** 私人聊天、摘要/协商生成、旧手动整理及有新记录的自动回顾共用每日额度；手动请求另检查 5 秒间隔，自动回顾不检查该间隔。普通记录读写不消耗该 AI 额度。空回顾不计额度；有内容的自动回顾按上下文读取计数，分批模型请求不逐次扣此数据库额度，失败重试可能再次计数。前端能展示“请求过于频繁或今日额度已用完”，原文“静默限流”应修正为“缺少事前说明和原因区分”。

- 后端仍限制 30 次/日 + 5 秒节流（`202610170001_core.sql:225-236`）
- 新版助手页删掉了旧版「每日最多 30 次」的提示，用户会被静默限流（错误文案见 `_shared/http.ts:18`）

---

## C. 真 bug / 契约不一致（建议优先修）

### C-01 头像：8 张图 vs 索引上限 5（HIGH）

> **进度：已修复。** `profile-data.ts` 统一校验与兼容读取；索引 6/7 合法并正常保留，真正越界时仅回退头像。以下为历史审计。

- `src/features/auth/profile.tsx:10` `avatar: z.number().int().min(0).max(5)`
- `src/features/auth/avatar-catalog.ts:2-11` 有 8 个条目，选择器遍历全部 8 个（`profile.tsx:36`）
- 后果：
  1. 选第 7、8 张后保存必然失败 → 「保存失败，请检查昵称或稍后重试。」
  2. 若 metadata 里存了 6/7，`safeParse` 失败 → 昵称静默回退成「知间朋友」、头像回退 0（`profile.tsx:11`、`:16`）
- 修法：把上限改为 `avatarCatalog.length - 1`（或同步数据迁移）

### C-02 「此前的私人整理」会莫名消失（MEDIUM）

> **进度：已去除改频率触发路径，旧数据兼容未完成。** 该问题针对旧手动整理表 `private_insights`：记录权限版本与当前版本不匹配时，数据可能仍在但不可读；并非所有自动回顾都会这样消失。011 迁移固定周期且不修改已有权限版本，保留已完成来信。关闭分析仍按产品规则删除对应结果，前端已有确认提示。旧版本绑定策略与旧接口清理仍需另行处理。

- 读策略绑定权限版本：`202610190008_private_insights.sql:26`（`p.enabled and p.version = private_insights.permission_version`）
- 每次开关/改频率都会 `version+1`，关闭时还会删数据：`202610190009_review_schedule.sql:72`、`202610190008_private_insights.sql:35`
- 前端在日历里渲染它们（`src/features/reviews/service.ts:38-41`，标题「此前的私人整理」）
- 后果：切换一次权限，历史整理读不出来，界面无任何解释

### C-03 `review_jobs` 6 种状态前端只覆盖 4 种（LOW）

- DB 枚举：`pending/running/done/skipped/failed/cancelled`（`202610190009_review_schedule.sql:13`）
- 前端只渲染 `skipped`、`failed`、`pending|running`（`src/features/reviews/pages.tsx:256-268`）；`cancelled` 静默无提示

### C-04 `/spaces/:id/notes` 缺 id 时发非法查询（MEDIUM）

- `src/features/notes/page.tsx:14` `const { id = "" } = useParams();` → `src/features/notes/service.ts:26` `.eq("relationship_id","")`
- 后果：PostgREST invalid-uuid 错误，界面显示「笔记读取失败」

### C-05 死代码 / 孤儿缓存键（LOW，但会误导排查）

- 定义但从未挂载路由或 import：
  - `CloudTasks`：`src/features/negotiation/cloud.tsx:723`
  - demo 的 `Tasks`：`src/features/negotiation/pages.tsx:226`
  - `LightAgreements`：`src/features/cards/agreements.tsx:9`
  - `PrivateInsight`：`src/features/insights/panel.tsx:4`
  - `src/features/spaces/templates.ts:2` 无人 import
- 副作用：`src/features/cards/service.ts:62`、`:147` 仍在失效键 `['light-agreements']` 上做 invalidate，真正被读取的是 `['agreements-page']`

### C-06 轻约定 / 共享任务的完成语义混用（关联 A-18）

> **进度：呈现层已修复。** 约定页重构后以状态胶囊区分：轻约定显示「你 / 对方」各自确认，共享任务显示全局状态，并保留说明卡；底层语义仍归 A-18 跟踪。以下为历史审计。

- 轻约定：`sender_done` / `recipient_done` 双人标记（`202610180006_wish_cards.sql:14-22`、`:73-76`）
- 共享任务：单一 `status`（`202610170001_core.sql:109-119`）
- 前端两种都用同一个复选框组件呈现，只靠小字区分（`src/features/cards/agreement-page.tsx:219-237`）

---

## D. 低优先级细节

### D-01 轻约定变更没有实时订阅

- `lightweight_agreements` 已在 publication 内（`202610180006_wish_cards.sql:86-90`），但读它的页面只订阅了 `relationship_wish_cards`（`src/features/cards/service.ts:52-59`）
- 实际靠 15 秒轮询刷新：`src/features/cards/agreements.tsx:17`、`src/features/cards/agreement-page.tsx:47`

### D-02 协商状态是弱类型

- `src/features/negotiation/cloud.tsx:20` `status: z.string()`，渲染用 `states[status] ?? status`（`:328`、`:464`）
- 后端将来新增状态会直接把英文原文显示给用户；对比卡片状态 / `role` / `decision` 都是精确 enum

### D-03 协商 realtime 频道无行过滤

- 对 `negotiations`、`shared_tasks`、`proposal_votes` 一律 `{event:"*"}`（`src/features/negotiation/cloud.tsx:59-78`）
- 多空间/多用户量级上升后会收到与本空间无关的刷新通知

---

## E. 反向清单：后端有、前端没接（供决策）

| 后端对象 | 现状 | 前端情况 |
|---|---|---|
| `private-insights` 边缘函数 | 【已删除】随 A-17 下线，013 迁移移除相关 RPC | 已无调用方 |
| `set_ai_permission(target_scope, allow_processing)` | 【已删除】013 迁移移除 | 仅历史测试名称保留 |
| `private_insights` 写路径 | 【已删除】`save_insight_admin` 已随 013 移除 | 只有读路径（日历"此前的私人整理"、导出） |
| `public.profiles` | 【已接通】014 迁移回填 + 成员互读 RLS + 保存同步（见 A-15） | 显示名已读写；头像仍存 auth metadata |
| `audit_events` | 表存在，客户端 deny all（`202610170001_core.sql:120-123,163`） | 无写路径（仅测试断言不可访问） |
| `personal_items.ai_opt_in` | 预留列，锁定 `false`（`202610190007_personal_items.sql:9,14`） | zod 也写死 `z.literal(false)`（`src/features/memo/service.ts:28`） |
| `personal-agent` 的 `includeNotes`/`noteIds`/读取笔记 | 【已移除】协商摘要选择器下线时一并删除，函数为纯聊天，无笔记读取路径 | 无任何调用方 |

---

## F. 已核对一致（不要误判为缺口）

- 邀请创建/接受/撤销：token 生成、SHA-256 哈希、24 小时一次性、撤销语义前后端一致（`supabase/functions/relationships/index.ts:19,42-58`、`202610170001_core.sql:184-204`、`src/features/spaces/invite.tsx:23-27,60-64`）
- 退出空间：关闭双方访问、取消未完成协商、撤销授权、删除本人笔记与聊天（`202610170001_core.sql:206-214`）
- 意愿卡 `send/reply/withdraw/complete` 四个动作与 `confirm: z.literal(true)`、`decision` 枚举完全对应（`supabase/functions/wish-cards/index.ts:3-8`、`202610180006_wish_cards.sql:35-79`）
- 协商全状态机（10 个状态）与全部动作 `start/join/draft/approve/generate/vote/task/revoke/cancel` 均在后端有实现；`version` 每次校验、双方同意才建共享任务、2 分钟租约超时重置（`202610170001_core.sql:69`、`202610170003_negotiation.sql:5-58,77,92-93`）
- 协商摘要仅本人可读、`consent: true` 强校验（`202610170001_core.sql:159`、`202610170003_negotiation.sql:31`）
- 私人助手会话真实落库：`agent_threads`/`agent_messages` 读写在 schema 与 RLS 内，问答同事务同时间戳（`202610170002_chat.sql:7`、`src/features/assistant/message-order.ts:2`）
- `personal_items` 全量 CRUD：RLS 仅本人、列级 insert/update 授权、游标索引匹配前端分页（`202610190007_personal_items.sql:2-23`）
- `private_notes` 增删改查与 `updated_at` 触发器（`202610170001_core.sql:150-155`、`202610190009_review_schedule.sql:159`）
- `ai_permissions` 读取 + `configure_review` 写入：当前由 011 迁移强制 `memo=7`、`emotion=5`，RPC 仅接受类型与授权开关，旧三参数接口已移除（`supabase/migrations/202610210011_fixed_review_cadence.sql`）。
- 隐私导出/删除链路完整：导出用到的 8 张表 × 全部列均存在；`erase_private_data` 覆盖笔记、聊天、备忘、洞察、回顾任务并级联 `personal_reviews`
- 演示模式隔离是受测契约：`src/test/provider.test.ts` 断言实时模式永不读写 localStorage
- 前端没有任何绕过 RLS 直接写共享表的代码（共享侧写入全部走 Edge Function → RPC）

---

## 修复优先级建议

| 优先级 | 项 | 说明 |
|---|---|---|
| P0 | ~~C-01 头像上限~~ | ✅ 已修复 |
| P0 | ~~A-16 邀请管理~~ | ✅ 已修复 |
| P0 | ~~A-17 手动整理接口下线~~ | ✅ 已下线 |
| P1 | ~~B-01/B-02/B-03~~ | ✅ 全部完成（调度、密钥说明、模型验收） |
| P1 | ~~C-02~~ / ~~C-04~~ | ✅ C-02 用户决策关闭；C-04 已修复（UUID 校验 + 友好提示） |
| P1 | ~~C-06~~ / ~~A-18~~ | 均已解决（C-06 呈现层 + A-18 迁移018） |
| P2 | A-01/A-02/A-03 留言闭环 | 需要后端补 kind / read / revise 语义，属产品决策 |
| P2 | ~~A-07 找回密码~~ / A-06 注销 | A-07 已实现（OTP 验证码）；A-06 仍待做 |
| P3 | A-09/A-10/A-11/A-12 本地化功能 | 若要求跨设备一致，需要新增用户偏好与首封信记录 |
| P3 | D-01/D-02/D-03 | 体验与健壮性优化 |
