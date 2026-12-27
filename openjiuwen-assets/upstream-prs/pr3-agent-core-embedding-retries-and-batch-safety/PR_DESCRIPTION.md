# Upstream PR #3 (`openJiuwen/agent-core`)

- **Live GitCode Issue**: https://gitcode.com/openJiuwen/agent-core/issues/2864
- **Live GitCode PR**: https://gitcode.com/openJiuwen/agent-core/pull/4629 (base branch: `develop`, commit `b326a7c00`)
- **CI & Review Status**: `ci-successful`（11/11 项全绿：`ut` / `codecheck` / `ruff_codecheck` / `sca` / `anti_poison` / `build` / `black_list` / `check_issue_link` / `check_pr_size`）+ `openJiuwen-cla/yes` + `1/1` 评审已解决
- **Branch**: `fix/embedding-retry-and-batch-safety`
- **Conventional Commit**: `fix(retrieval): prevent OpenAIEmbedding retry amplification and cancel failed embed_documents batches`

---

## 问题背景与生产根因

在「知间（Between Us）」生产环境使用 `OpenAIEmbedding` 对接 DashScope / OpenAI 兼容向量服务时，排查出 `agent-core` `develop` 分支 `APIEmbedding`、`OpenAIEmbedding` 与 `DashscopeEmbedding` 的 4 个真实可靠性缺陷：

1. **重试风暴放大为 `N * (N + 1)`**：`OpenAIEmbedding.__init__` 同时把 `max_retries=self.max_retries` 传给底层 `openai.AsyncOpenAI` / `openai.OpenAI`，外层 `_get_embeddings` / `_get_embeddings_sync` 又套 `for attempt in range(self.max_retries):`，导致默认 `max_retries=3` 发出 `3 × (1 + 3) = 12` 次 HTTP 请求（同仓 `OpenAIModelClient` 已设 SDK `max_retries=0`，`OpenAIEmbedding` 遗漏）。
2. **`max_retries=0` 必崩**：`for attempt in range(0)` 一次都不执行，直接落入 `RETRIEVAL_EMBEDDING_UNREACHABLE_CALL_FAILED`。
3. **永久性 4xx 浪费重试 + `embed_documents` 失败未取消兄弟批次 + 未校验非正 `batch_size`**：HTTP 400/401/403/404 依然消耗全部重试；`asyncio.gather` 单批失败后其余并发批次继续后台发请求；`batch_size <= 0` 静默返回 `[]`。
4. **缺少显式 `close()` / `aclose()` 清理**：`OpenAIEmbedding` 创建了 `httpx.AsyncClient` 与 `httpx.Client` 但无显式关闭接口。

## 修复内容

- 补丁文件：[fix_embedding_retries_and_batch_safety.patch](fix_embedding_retries_and_batch_safety.patch)
- **修改源码**：
  - `openjiuwen/core/retrieval/embedding/api_embedding.py`：新增 `_max_attempts()`、`_is_retryable_request_error()`、`_parse_retry_after()` / `_retry_delay()`（指数退避 + `Retry-After` / `retry-after-ms` 响应头解析）、`_resolve_batch_size()`、`_gather_with_cancel()`、`close()` / `aclose()`，以及同步批次失败 Future 取消。
  - `openjiuwen/core/retrieval/embedding/openai_embedding.py`：底层 `AsyncOpenAI` / `OpenAI` 显式设 `max_retries=0`，外层统一使用指数退避 + `Retry-After` + 非重试 4xx 快速失败，补齐 `try/finally` 的 `aclose()` / `close()`。
  - `openjiuwen/core/retrieval/embedding/dashscope_embedding.py`：同步基类 `_max_attempts()`、`_resolve_batch_size()`、`_gather_with_cancel()` 与 `close()` / `aclose()`。
- **回归单测**：`tests/unit_tests/core/retrieval/embedding/test_api_embedding.py` 与 `test_openai_embedding.py`（共 **106/106 passed**，含真实 `openai` SDK + `httpx.MockTransport` 端到端断言 `max_retries=3` 恰好发 3 次 HTTP 请求）。
