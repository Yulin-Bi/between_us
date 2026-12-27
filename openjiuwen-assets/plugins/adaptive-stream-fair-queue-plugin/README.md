# 双通道公平排队与安全流式输出插件 (`adaptive-stream-fair-queue-plugin`)

> **资产类型**：`plugin`（openJiuwen 原生插件） ｜ **版本**：`1.0.0`

## 这个插件能帮你解决什么问题？

做多用户 AI 聊天产品时，只要开了流式打字机效果和高峰并发，很快就会遇到三个很棘手的问题：

1. **大流量把自带 Key / VIP 用户堵死**：如果所有请求挤在一条队列里，平台高峰一冲上来，自带 Key 的用户也跟着排长队甚至超时。
2. **敏感词正好被流式切成了两半**：比如一段 UUID 或 `service_role` 被切成 `"service_"` 和 `"role"` 两片吐出来，逐片过滤根本拦不住，前半截已经发到用户屏幕上了。
3. **吐到一半发现违规或用户撤权了，收不回来**：普通流式接口只能硬着头皮继续吐，没法通知前端把已经显示的半截内容清掉重来。

本插件把「知间」生产环境里跑的公平排队器和流式安全闸门打包成独立插件，开箱就能用。

## 插件里包含什么？

- **`tools/fair_queue_stream_tool.py`（`DualLaneFairQueue`、`SafeStreamGate`、`StreamQueueControlTool`）**：
  - **双通道公平排队器 (`DualLaneFairQueue`)**：平台通道与个人自带 Key 通道各自按先后排队，两条队列都有人时**轮流放行**、空着时共享并发槽；支持预留槽防插队、连续快速提交时开短时突发位，以及 12 秒无进展提前熔断（不让用户干等死扛）。
  - **跨分片边界暂留 (`split_stream_fragment`)**：每吐出一片文字，都把末尾最多 35 个可能属于 UUID 或内部字段前缀的字符先捏在手里，等下一片拼完确认安全再放出去。
  - **原子撤回与切换缓冲 (`SafeStreamGate`)**：流式过程中一旦扫出违规词、UUID 或内部字段，立刻发一条 `reset` 事件通知前端清空屏幕，后续自动切到整段缓冲模式输出安全文案。
- **`rails/safe_stream_output_rail.py`（`SafeStreamOutputRail`）**：
  - 挂在 `after_model_call` 上，自动给模型最终输出做一遍流式闸门复查，拦住任何漏网的 UUID、系统字段名和控制字符，必要时切换成友好提示。

## 适用场景

- 同时提供“平台免费额度”和“用户自带 Key / 会员通道”的多租户 AI 服务
- 任何带 SSE 打字机输出、又对隐私和合规有底线要求的客服、医疗、金融、办公助手

## 运行测试

```bash
pytest openjiuwen-assets/plugins/adaptive-stream-fair-queue-plugin/tests -v
```
