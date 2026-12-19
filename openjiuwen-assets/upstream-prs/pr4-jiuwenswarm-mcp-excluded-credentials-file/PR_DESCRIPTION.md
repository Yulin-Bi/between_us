# Upstream PR #4 (`openJiuwen/jiuwenswarm`)

- **Live GitCode Issue**: https://gitcode.com/openJiuwen/jiuwenswarm/issues/8663
- **Live GitCode PR**: https://gitcode.com/openJiuwen/jiuwenswarm/pull/12888 (base branch: `develop`, commit `f347c177e5`)
- **CI & Review Status**: `ci-successful` + `AI-Reviewed`（`openjiuwen-bot` R2 复检 `PASS`，`0 Must Fix / 0 Should Fix / 0 Nice to Have`）+ `openJiuwen-cla/yes` + `2/2` 评审已解决
- **Branch**: `fix/mcp-excluded-credentials-file-validation`
- **Conventional Commit**: `fix(marketplace): reject missing or archive-excluded MCP token credentials.file during publish`

---

## 问题背景与真实复现

在打包发布 MCP 连接器资产 `postgres-ace-playbook-connector` 时，若 `manifest.json` 声明 `"credentials": {"type": "token", "file": "config/credentials.json"}`，`build_asset_package()` 会出现静默降级缺陷：

1. `safe_archive.collect_archive_files()` 按 `EXCLUDED_FILES` 静默剔除 `credentials.json` / `token.json` / `tokens.json`（及大小写变体与剔除目录如 `OUT/`），但原样保留 `manifest.json`；
2. `asset_publish_adapters.normalize_and_validate()` 调用 `load_mcp_package(snapshot)` 时，后者出于本地安装容错把 `credentials_type` 静默降级为 `"none"`；
3. 对 `stdio-mcp` / `remote-mcp` 会误报 `UNDEFINED_PLACEHOLDER`，对无占位符的 `skill-only` / `cli` 包则直接校验放行并打出一个 `manifest.json` 指向已删文件的损坏 zip。

## 修复内容

- 补丁文件：[fix_mcp_excluded_credentials_file.patch](fix_mcp_excluded_credentials_file.patch)
- **修改源码**：`jiuwenswarm/server/runtime/marketplace/asset_publish_adapters.py`
  - 保持 `load_mcp_package()` 本地运行时容错降级契约不变；
  - 在 `identity.kind == "mcp"` 发布校验段新增 `_is_archive_excluded_ref()`（与 `safe_archive` 大小写折叠目录、文件、`.key/.p12/.pfx`、`.env*` 规则严格对齐）与 `_validate_mcp_token_credentials(package: McpPackageManifest)`：
    - `credentials.type == "token"` 缺少或空白 `credentials.file` 时报 `INVALID_PACKAGE`；
    - 命中归档剔除文件名或目录（含 `OUT/`、`Node_Modules/`、`__PYCACHE__/` 等大写变体）时报 `INVALID_REFERENCE (field="credentials.file")` 并给出明确改名指引（如 `config/token_schema.json`）；
    - 文件缺失/不可读被降级为 `None` 时报 `INVALID_REFERENCE`，杜绝损坏发布包。
- **回归单测**：`tests/unit_tests/server/marketplace/test_asset_publish_adapters.py` 与 `test_asset_package_builder.py`（含 `stdio-mcp` 与 `skill-only` 端到端测试及 16 组路径/模板参数化用例，**125/125 passed**）。
