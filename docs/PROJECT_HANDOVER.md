# 知间接手指南

这份指南适用于换账号、换电脑或新会话。对话历史不是部署凭证。先打开现有仓库，核对本地提交与线上状态，再决定是否需要同步。

## 前十分钟

1. 在项目根目录运行下列只读命令核对当前提交与工作区状态。另行保管环境文件、SSH 配置、证书和 Android 签名材料。
2. 阅读 [协作约定](../AGENTS.md)、[阶段历史](OPTIMIZATION_HISTORY.md)、[下一步](ROADMAP.md)。当前发布目录、镜像和回退入口以[运维手册](operations/DEPLOYMENT_AND_OPS.md)开头为准。
3. 先用 [回归清单](REGRESSION_TESTS.md) 跑与任务相关的最小测试。新电脑按 [README](../README.md) 和 [Agent 说明](../agent-server/README.md) 准备 Node 22、Python 3.12 和锁定依赖。主应用读取本机环境变量，独立演示不需要云端配置。

```sh
git status -sb
git log -5 --oneline
git branch -vv
git diff --stat
git diff --cached --stat
```

### 换机或换账号接手

同一台电脑换账号时，直接选择原有项目目录即可；换机时克隆远端主分支，并另行迁移环境文件、SSH 配置与签名材料（均不入库）。核对本地与远端提交关系后再继续开发。

## 从症状找代码

| 现象 | 优先检查 | 判定方法 |
| --- | --- | --- |
| 首登没空间、邀请码失效 | [目录](../src/features/spaces/service.ts)、[邀请](../src/features/spaces/invite.tsx)、[身份](../src/lib/session-boundary.ts) | 区分空响应、合法空结果、网络错误、会话变化 |
| 协商重复、草稿丢失 | [协商](../src/features/negotiation/pages.tsx)、[约定](../src/features/cards/agreement-page.tsx) | 对照请求编号、版本、最终数据库行与双方界面 |
| 私人整理、双稿与分享 | [编辑](../src/features/negotiation/brief-editor.tsx)、[多轮对齐抽屉](../src/features/negotiation/brief-align-sheet.tsx)、[整理](../agent-server/app/agents/brief_alignment.py)、[分享](../src/features/negotiation/brief-sharing.tsx) | 保留默认参考，支持真流式多轮表达对齐。分开查本人历史、对方可见内容和共同建议，先用合成信息验证 |
| 私人助手未查或越权读取 | [读取策略](../agent-server/app/agents/chat_reads.py)、[工具过滤](../agent-server/app/agents/chat_filters.py)、[助手](../agent-server/app/agents/personal_assistant.py) | 分别看允许、要求、实际调用、命中、回答使用了什么。显示来源不能证明回答正确 |
| 聊天中断、重试和恢复 | [聊天页面](../src/features/assistant/page.tsx)、[请求协议](../src/features/assistant/chat/request-protocol.ts)、[后端](../agent-server/app/main.py) | 分清请求未到、已认领、已落库但响应丢失与明确取消 |
| 个人 Key 失效 | [连接管理](../agent-server/app/personal_keys.py)、[模型设置](../src/features/assistant/chat/model-settings.tsx) | 检查当前账号、会话、时效、近期使用和服务重启。日志不打印票据或个人 Key |
| 更正后仍引用旧信息 | [提炼](../agent-server/app/memory/consolidation.py)、[召回](../agent-server/app/memory/dual_domain.py)、[回顾](../agent-server/app/agents/recap_engine.py) | 分开检查撤权、候选排序、工具返回和模型实际采用。记忆更新时间不能证明事件发生时间 |
| 关怀和关系建议 | [关怀](../agent-server/app/agents/mango_care.py)、[建议](../agent-server/app/agents/advice_engine.py) | 检查授权、免打扰、最早发送窗口、接收方反馈和任务队列 |

## 交付顺序

正式网页由香港 Caddy 提供，`api` 子域为 FastAPI + openJiuwen Agent 服务，`db` 子域为自建 Supabase（PostgreSQL 15.8 + pgvector，189 个迁移文件，最新编号 193）。应用的生产地址、配置名和测试入口见 [README](../README.md)。不要把测试夹具构建或调试 APK 当成线上版本。

本地验证后对照发版前的 Git、数据库结构、Agent 镜像及 Web 链接。生产变更前须有数据库、旧应用和网页备份，并在隔离环境恢复、检查权限和演练回退。发布后核对网页资源、就绪、登录、双账号核心路径及测试数据清理。只提交通过验收的内容。Git 提交、推送和移动端发包分别记录。

## 可复制给新会话的第一条消息

> 请先阅读仓库根目录 AGENTS.md、docs/PROJECT_HANDOVER.md、docs/ROADMAP.md 和最新运维记录。先核对 Git 和当前实现，告诉我有哪些本地未同步内容，区分已上线、只在本地通过、尚未验证的部分。按我指定的目标先复现，再逐批说明方案后修改。不要输出任何凭据。
