# 零原文出站决策与授权脱敏建议插件 (`closed-enum-zero-leak-advisor`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.1.0`

## 这个插件能帮你解决什么问题？

在很多隐私要求极高的场景里（比如伴侣/家庭关怀、医疗随访、HR 沟通、企业内控），我们想借助外部大模型做“要不要提醒、该怎么提醒”的判断，但又**绝不能把未经脱敏的私密细节泄漏给另一方**。

本插件在 **100% 保持 v1.0.0 零原文闭合枚举模式向后兼容** 的前提下，升级为**双模式架构**：

1. **默认 `closed_enum` 零原文出站模式**：
   - 本地提炼不含原文的闭合状态标签（`company` / `overload` / `support`）与 `relationship_type`（`couple/family/friend/roommate/default`）、`time_period`（`morning/afternoon/evening`）闭合枚举；
   - 同步 `_THIRD_PARTY_MSG` 保护（「不想看工作群消息」「不想收老板消息」不再误静音）及官方情绪「想念」与高频困扰词识别；
   - 外部模型只做选择题，文案完全本地拼装并执行 ≥4 字原文碰撞静默撤回。
2. **可选 `authorized_deidentified` 授权脱敏模式**：
   - `prepare_authorized_prompt_payload(...)`：先执行零 LLM 本地免打扰/已恢复门禁，再把触发方明确授权的近期情绪、触发方 `care/conflict/tone/avoid` 偏好（自动剔除 `focus`、UUID、内部 ID 与 S3 强凭据）、已确认个人习惯记忆、接收方无 ID 风格指引与近期标题防重装入围栏上下文；
   - `audit_deidentified_output(...)`：4 层输出隐私防火墙——Layer 1 强凭据/UUID/内部标识拦截、Layer 2 6-gram/短笔记原文与工作/医疗/财务/人名/具体时刻/大额金额拦截（支持共享记忆白名单豁免）、Layer 3 偏好/个人记忆原句（8-gram）与跨人归因拦截、Layer 4 格式/反诊断/反说教与近期标题防重，返回明确违规码供单次改写或 Fail-Closed 静默。

## 插件里包含什么？

- **`tools/zero_leak_advisor_tool.py`（`ZeroLeakAdvisorTool`）**：
  - `extract_safe_signals`：本地解析私密记录（含 `_THIRD_PARTY_MSG` 防误静音、「想念」与高频困扰词、可选 `relationship_type` / `time_period` 闭合枚举），输出零原文状态标签和允许动作列表。
  - `validate_outbound_payload`：出站门禁，核对准备发往外部模型的 JSON 只含白名单闭合枚举，一旦夹带任何自由文本、未知字段或非法枚举值立刻拦截。
  - `render_local_advice`：按模型选出的动作枚举 + 接收者本地偏好（`brief` / `concrete` / `timing`）生成纯本地文案，并自动检测是否与私密原笔记存在 ≥4 字重叠。
  - `prepare_authorized_prompt_payload`：授权脱敏模式输入组装与安全门禁。
  - `audit_deidentified_output`：授权脱敏模式 4 层输出隐私防火墙。
- **`rails/zero_leak_outbound_rail.py`（`ZeroLeakOutboundRail`）**：
  - 在 `before_model_call` 拦截包含“保密 / 免打扰 / 别告诉”标记的私密段落被意外塞进外部模型请求。
  - 在 `after_model_call` 默认（`closed_enum`）拒绝越出动作白名单的自由生成内容；开启 `mode="authorized_deidentified"` 时对输出执行 4 层输出隐私防火墙，违规即 Fail-Closed 静默。

## 适用场景

- 伴侣、家庭、好友、室友空间的无压力关怀提醒
- 医疗心理随访、HR 员工关怀、高合规金融客服等严禁隐私串漏的外部模型调用

## 运行测试

```bash
pytest openjiuwen-assets/plugins/closed-enum-zero-leak-advisor/tests -v
```
