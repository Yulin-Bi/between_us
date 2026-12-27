# 人工确认写操作与防误改插件 (`confirmable-action-draft-plugin`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.1.0`

## 这个插件能帮你解决什么问题？

给 AI 接上“记随记、建待办、改待办、勾选完成、发消息、改工单”这类写入能力后，线上最容易踩 6 个坑：

1. **没问过用户就直接改库**：模型理解偏差，一句话就把重要记录改坏或误勾完成。
2. **凭空编造记录 ID 或泄露内部 UUID**：模型没查列表就瞎猜 UUID，或草案卡片意外带出内部 `targetId`。
3. **只改一个字段，把原内容弄丢了，或误改已完成事项**：用户只想“把截止日期改到周五”，模型却清空标题；或者直接修改已完成待办而不是先重新打开。
4. **一轮对话甩出多张互相打架的操作卡**：同一轮既新建又修改或勾选完成，把用户看懵。
5. **敏感凭据被写进随记或待办**：用户在聊天里贴了 API Key、JWT、银行卡号或身份证号，被原样起草落库。
6. **弹窗还没点确认，账号已经换了**：用户中途退出或切换账号后，旧弹窗点下去把数据写到了错误账号名下。

本插件把这套在「知间」生产环境打磨成熟的保护机制抽成独立组件，任何需要“AI 起草、人拍板”的助手都能直接装上用。

## 插件里包含什么？

- **`tools/confirmable_draft_tool.py`（`ConfirmableWriteDraftTool`）**：
  - `register_read`（`register_records`）：为本轮查出来的**未完成与已完成**记录统一分配 `1, 2, 3...` 临时编号（`ref`），并彻底剥离真实数据库 `id`，模型全程不碰 UUID。
  - `draft_create`：生成新建待办待确认卡片（`requires_confirmation: true`），只做校验、不写数据库。
  - `draft_create_memo`：生成新建随记确认卡片（`kind="memo"`，自动提炼单行 `title` 预览并保留完整 `detail` 正文）。
  - `draft_update`：强制要求传入本轮读到的未完成项 `ref`，局部修改时自动保留未改动字段，拒绝直接修改已完成项，内容和日期都没变时拒绝无意义修改。
  - `draft_complete`：凭 `ref` 与 `done=true/false` 生成待办勾选完成或重新打开确认卡片（`kind="todo_complete"`），防止重复标记完成或重复重新打开；已完成项仅允许经 `draft_complete(done=False)` 重新打开。
  - **强凭据校验与公开草案清洗（`has_strong_credential` / `sanitize_public_draft`）**：所有草案构建内置 API key、JWT、PEM 私钥、数据库连接串、Luhn 银行卡号与 18 位校验身份证号拦截，且 `sanitize_public_draft` 自动剥离内部 `targetId` / `target_record_id` 防止 UUID 外泄。
  - `check_shareable`：如果草案要发给别人，自动检查有没有漏进用户明确说过“保密 / 别告诉对方”的片段或强凭据。
  - `verify_commit`：在真正提交前比对账号和登录代数（`session_epoch`），一旦中途切号或重登就拦截旧卡片。
- **`rails/write_confirmation_rail.py`（`WriteConfirmationRail`）**：
  - 在 `before_tool_call` 自动拦截带真实 UUID 的越权直写/改写/勾选，以及同一轮重复生成的冲突写草案（覆盖 `draft_create` / `draft_create_memo` / `draft_update` / `draft_complete`）。
  - 在 `after_tool_call` 自动核对草案结构必须带确认标记、并纵深剥离内部 `targetId` 字段。
  - 在 `after_model_call` 兜底检查：如果这一轮写操作被拦截或失败，不允许模型嘴上说“已经帮你保存好了”。

## 适用场景

- 个人待办、随记、日程、笔记和提醒助理
- 企业 OA 审批、CRM 改单、工单流转、运维变更助手
- 需要“先给草稿预览，再对外发送消息”的协作型 Agent

## 运行测试

```bash
pytest openjiuwen-assets/plugins/confirmable-action-draft-plugin/tests -v
```
