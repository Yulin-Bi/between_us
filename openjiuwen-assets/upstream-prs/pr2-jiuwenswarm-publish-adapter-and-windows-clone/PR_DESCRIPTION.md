# Upstream PR #2 & Issue (`openJiuwen-ai/jiuwenswarm`)

- **Live GitCode PR**: https://gitcode.com/openJiuwen/jiuwenswarm/pull/11940 (base branch: `develop`, **已合并入 `develop`**, `ci-successful`, `AI-Reviewed PASS`)
- **Branch**: `fix/publish-adapter-max-tokens-false-positive`
- **Conventional Commit**: `fix(marketplace): avoid flagging LLM max_tokens config keys as sensitive credentials`

---

## Bug Description & Real Reproduction

While validating our `agent_template` package (`neutral-privacy-mediator`) against `jiuwenswarm.server.runtime.marketplace.asset_package_builder.build_asset_package`, a standard `config/model.json` containing `"max_tokens": 1500` failed with:

```text
jiuwenswarm.server.runtime.marketplace.asset_publish_adapters.PublishValidationError:
  SENSITIVE_CONTENT (field='integration'): Credential values must be placeholders
```

### Root Cause (`asset_publish_adapters.py:165-210`)

```python
_SENSITIVE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|cookie)", re.I
)
...
elif not isinstance(value, str) and value is not None and _SENSITIVE.search(key):
    _fail(
        "SENSITIVE_CONTENT", "integration", "Credential values must be placeholders"
    )
```

Because `_SENSITIVE` matches the bare substring `token` anywhere in a config key name, standard non-secret LLM numeric parameters in `model.json` — such as `max_tokens`, `max_output_tokens`, `max_completion_tokens`, `context_tokens`, and `budget_tokens` — are falsely flagged as leaked credential secrets!

## Proposed Fix

Add a small allowlist pattern `_NON_SECRET_TOKEN_COUNT_KEY` for numeric LLM token-budget configuration keys (`max_tokens`, `max_output_tokens`, `max_completion_tokens`, `min_tokens`, `context_tokens`, `budget_tokens`, `token_limit`, `tokens_limit`) while preserving 100% strict credential scanning for all real auth tokens (`access_token`, `auth_token`, `refresh_token`, `api_token`, `bearer_token`, `token`, etc.).

- Patch file: [fix_max_tokens_false_positive.patch](fix_max_tokens_false_positive.patch)
- Regression unit test: [test_publish_adapter_max_tokens_fix.py](test_publish_adapter_max_tokens_fix.py)

## Verification

```bash
pytest openjiuwen-assets/upstream-prs/pr2-jiuwenswarm-publish-adapter-and-windows-clone/test_publish_adapter_max_tokens_fix.py -v
```
