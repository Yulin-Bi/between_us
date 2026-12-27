# Upstream Issue Follow-up Comment (`openJiuwen-ai/jiuwenswarm#5951`)

- **Existing Upstream Issue**: `https://github.com/openJiuwen-ai/jiuwenswarm/issues/5951` (`[Bug]: Introduction video Git LFS object is missing`)
- **Action**: Do **not** open a duplicate Issue — post this reproducible Windows verification & workaround as a follow-up comment on `#5951`.

## Environment

- OS: Windows 11 (NTFS default `MAX_PATH = 260`)
- Verified on `origin/develop` (`262c462d2`)

## Additional Reproduction Details (Windows)

1. **Missing Git LFS remote objects (HTTP 404)**:
   - `.gitattributes` line 1 tracks all `*.mp4` files with Git LFS (`*.mp4 filter=lfs diff=lfs merge=lfs -text`).
   - Six pointer files under `docs/assets/videos/` (including `JiuwenSwarm_Introduction.mp4`, `oid sha256:f07d54f9a0fde83a498ad4e25132684536fc5cd3f1f3f00ec4f2e39123f66ce8`, `size 27086121`) still fail smudge checkout on fresh clones.
2. **Windows `MAX_PATH` checkout failure**:
   - Long Chinese filenames under `docs/zh/extension/` (up to 256 UTF-8 bytes in relative path, e.g., `docs/zh/extension/6.【调试与辅助开发】OpenJiuwen 扩展调试与 AI 辅助开发.md`) also exceed Windows' default 260-char path limit unless `core.longpaths=true` is enabled.

## Verified One-Line Workaround for Windows Developers

```bash
GIT_LFS_SKIP_SMUDGE=1 git -c core.longpaths=true clone https://github.com/openJiuwen-ai/jiuwenswarm.git
```

## Suggested Upstream Fix

1. Push the 6 missing LFS objects to remote LFS storage (or host demo videos via release assets / CDN instead of blocking source clones via `.gitattributes`);
2. Document `git -c core.longpaths=true` in `README.md` under Windows Quick Start.
