---
name: byok-key-governance
version: "1.1.0"
display_name: "多租户 BYOK 临时密钥安全治理规范"
description: "指导多租户 Agent 应用使用分片内存加密票据、会话 AAD 绑定、出站白名单与带 ReDoS 保护的 S3 强凭证清洗 Rail 托管用户自备 API Key。"
tags:
  - security
  - byok
  - multi-tenant
  - openjiuwen
---

# 多租户 BYOK 密钥治理规范

1. **绝不落盘、绝不进 SDK 全局连接池**：将用户自备密钥通过 `EphemeralTicketVault.issue(binding, raw_key)` 加密成会话票据；Wrapping Key 仅常驻内存，密文仅由前端会话持有。
2. **严格会话绑定**：使用 `derive_session_binding(owner_id, session_id)` 生成 AEAD 关联数据，跨用户或跨会话重放自动失效。
3. **末层白名单注入与报错脱敏**：出站前通过 `DispatchPolicy.validate_request(method, url)` 校验允许的模型端点，非 2xx 响应统一经 `sanitize_error_body` 脱敏，防止上游网关回显密钥片段。
4. **挂载 S3 强凭证防泄漏 Rail 与日志清洗**：在 Agent 执行链路挂载 `CredentialRedactionRail`，兜底清洗云密钥（AWS/阿里云/腾讯云/OpenAI/GitHub）、PEM/JWT/数据库连接串、Luhn 银行卡号与 18 位身份证号（内置 150ms fail-closed 防 ReDoS），并用 `sanitize_log_payload` 清洗结构化日志。
