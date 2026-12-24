# 先确认再执行：写操作防误改插件 (`confirmable-action-draft-plugin`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.0.0`

## 这个插件能帮你解决什么问题？

给 AI 接上“改待办、改日程、发消息、改工单”这类写入能力后，线上最容易踩 5 个坑：

1. **没问过用户就直接改库**：模型理解偏差，一句话就把重要记录改坏了。
2. **凭空编造记录 ID**：模型没查列表就瞎猜一个 UUID 或旧标题去更新，结果改错对象。
3. **只改一个字段，把原内容弄丢了**：用户只想“把截止日期改到周五”，模型却把标题或备注覆盖清空。
4. **一轮对话甩出多张互相打架的操作卡**：同一轮既新建又修改，把用户看懵。
5. **弹窗还没点确认，账号已经换了**：用户中途退出或切换账号后，旧弹窗点下去把数据写到了错误账号名下。

本插件把这套在「知间」生产环境打磨成熟的保护机制抽成独立组件，任何需要“AI 起草、人拍板”的助手都能直接装上用。

## 插件里包含什么？

- **`tools/confirmable_draft_tool.py`（`ConfirmableWriteDraftTool`）**：
  - `register_read`：把本轮查出来的记录按顺序编成 `1, 2, 3...` 临时编号（`ref`），模型全程不碰真实数据库 UUID。
  - `draft_create`：生成新建待确认卡片（`requires_confirmation: true`），只做校验、不写数据库。
  - `draft_update`：强制要求传入本轮读到的 `ref`，局部修改时自动保留未改动字段，内容和日期都没变时拒绝无意义修改。
  - `check_shareable`：如果草案要发给别人，自动检查有没有漏进用户明确说过“保密 / 别告诉对方”的片段。
  - `verify_commit`：在真正提交前比对账号和登录代数（`session_epoch`），一旦中途切号或重登就拦截旧卡片。
- **`rails/write_confirmation_rail.py`（`WriteConfirmationRail`）**：
  - 在 `before_tool_call` 自动拦截带真实 UUID 的越权直写和同一轮重复生成的冲突写草案。
  - 在 `after_tool_call` 自动核对草案结构必须带确认标记、不含内部字段。
  - 在 `after_model_call` 兜底检查：如果这一轮写操作被拦截或失败，不允许模型嘴上说“已经帮你保存好了”。

## 适用场景

- 个人待办、日程、笔记和提醒助理
- 企业 OA 审批、CRM 改单、工单流转、运维变更助手
- 需要“先给草稿预览，再对外发送消息”的协作型 Agent

## 运行测试

```bash
pytest openjiuwen-assets/plugins/confirmable-action-draft-plugin/tests -v
```
