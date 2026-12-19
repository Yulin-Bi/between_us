# 多租户会话级 BYOK 临时密钥托管插件 (`ephemeral-byok-key-vault`)

> **资产类型**：`plugin`（openJiuwen Agentic Hub 原生插件） ｜ **版本**：`1.0.0`

## 解决什么问题

多租户 AI 应用支持用户自带 API Key（BYOK）时，常见四大安全隐患：
1. 把用户明文 Key 放进数据库或进程全局 HTTP 客户端缓存（易泄漏且无限驻留内存）；
2. 票据未绑定登录会话，被跨账号重放；
3. 模型服务报错（401/429/500）把密钥片段原样回显到前端或监控日志；
4. 调试日志、工具输出或模型正文意外打印出 `sk-...` 或 `Bearer ...`。

本插件提供完整可运行的零落盘安全组件：
- `tools/ephemeral_key_vault.py`：`derive_session_binding`、`EphemeralTicketVault`（每票据独立 256 位 AES-GCM 内存密钥 + AAD 会话绑定 + TTL 自动过期 + 即时吊销）与 `DispatchPolicy`（出站白名单 + 错误响应脱敏）。
- `rails/credential_redaction_rail.py`：`CredentialRedactionRail`（兼容 openJiuwen `AgentRail`）与 `redact_credentials`，自动清洗模型输出和日志中的密钥与票据串。

## 运行测试

```bash
pytest openjiuwen-assets/plugins/ephemeral-byok-key-vault/tests -v
```
