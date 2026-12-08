# Upstream Issue Report (`openJiuwen-ai/jiuwenswarm`)

- **Target Repository**: `https://github.com/openJiuwen-ai/jiuwenswarm/issues/new`
- **Title**: `[Bug] Fresh git clone fails on Windows due to missing Git LFS video objects (HTTP 404) and >260 char paths under .doc_project_maintainer/`

## Environment

- OS: Windows 11 (NTFS default `MAX_PATH = 260`)
- Git + Git LFS installed (`git clone https://github.com/openJiuwen-ai/jiuwenswarm.git`)

## Reproduction & Observed Errors

1. **Missing Git LFS remote objects (HTTP 404)**:
   - `.gitattributes` line 1 tracks all `*.mp4` files with Git LFS (`*.mp4 filter=lfs diff=lfs merge=lfs -text`).
   - Six pointer files under `docs/assets/videos/` (including `JiuwenSwarm_Introduction.mp4`, `oid sha256:f07d54f9a0fde83a498ad4e25132684536fc5cd3f1f3f00ec4f2e39123f66ce8`, `size 27086121`) fail smudge checkout on GitHub mirror clones with HTTP 404.
2. **Windows `MAX_PATH` checkout failure**:
   - Deeply nested files under `.doc_project_maintainer/` exceed 260 characters when cloned under a standard user directory (e.g., `C:\Users\<name>\Desktop\...`).

## Verified Workaround

```bash
GIT_LFS_SKIP_SMUDGE=1 git -c core.longpaths=true clone https://github.com/openJiuwen-ai/jiuwenswarm.git
```

## Suggested Upstream Fix

1. Push the 6 missing LFS objects to GitHub LFS storage (or host intro videos via release assets / external CDN instead of blocking every source clone via `.gitattributes`);
2. Document `git -c core.longpaths=true` in `README.md` under Windows Quick Start, or shorten nested filenames under `.doc_project_maintainer/`.
