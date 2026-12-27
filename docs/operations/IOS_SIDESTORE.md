# 知间 · iOS 无 Mac 云端打包与 SideStore 自签续约指南

本指南用于通过 **GitHub Actions（`macos-15` 云端 Xcode）** 无 Mac 编译知间 iOS 无签名安装包（`.ipa`），供个人与熟人通过 **SideStore**（或 **AltStore**）自签安装并实现 7 天免电脑自动续签。

## 1. GitHub Actions 首次配置（仅需 1 次）

1. 打开仓库的 **Settings → Secrets and variables → Actions → New repository secret**。
2. 新增 1 个 Secret：
   - **Name**：`VITE_SUPABASE_PUBLISHABLE_KEY`
   - **Secret**：填入本地 `.env.local` 中的 `VITE_SUPABASE_PUBLISHABLE_KEY` 值。
   - 其余 3 项公网地址已内置默认值（`https://db.zhijianapp.online`、`https://api.zhijianapp.online`、`https://zhijianapp.online`），如需指向其他实例可在 **Variables** 中覆盖。

## 2. 一键云端打包 `.ipa`

1. 进入仓库 **Actions → Build iOS IPA (SideStore / AltStore)**，点击右侧 **Run workflow**。
2. 保持默认参数即可（如准备把 `.ipa` 与 `sidestore-source.json` 托管到自有域名 `zhijianapp.online` 供私有仓库熟人免代理直连，可将 `source_base_url` 填为 `https://zhijianapp.online/downloads`）。
3. 等待约 5–8 分钟构建完成后，可在当前运行页底部的 **Artifacts** 或仓库 **Releases** 中下载：
   - `zhijian-ios-unsigned.ipa`（无签名安装包）
   - `zhijian-ios-unsigned.ipa.sha256`（完整性校验）
   - `sidestore-source.json`（SideStore / AltStore 订阅源）
   - `zhijian-icon-1024.png`（1024×1024 不透明图标）

## 3. 托管到自有服务器（私有仓库推荐）

若 GitHub 仓库为私有，SideStore 无法直接匿名拉取 GitHub Release 附件。把下载下来的 `zhijian-ios-unsigned.ipa` 改名为 `zhijian-ios.ipa`，连同 `sidestore-source.json` 上传至服务器 `/home/ubuntu/zhijian/web/downloads/` 即可：

- **订阅源地址**：`https://zhijianapp.online/downloads/sidestore-source.json`
- **IPA 直链**：`https://zhijianapp.online/downloads/zhijian-ios.ipa`

## 4. iPhone 熟人端 SideStore 安装与自动续签

1. **首次初始化 SideStore**：在 Windows 电脑用 AltServer / SideServer 连数据线为 iPhone 安装 SideStore 并导入一次配对文件（Pairing File）；此后脱离电脑。
2. **配置本地回环 VPN**：在 App Store 安装免费的 **WireGuard** 并导入 SideStore 官方 `SideStore.conf`（如日常使用小火箭等代理软件，可添加 `10.7.0.1/32` 路由规则避免切 VPN）。
3. **安装知间**：打开 WireGuard（手机连 Wi-Fi）→ 打开 SideStore → **Sources（源）** 添加订阅源链接（或直接导入 `.ipa` 文件）→ 点击安装「知间」。
4. **免手动自动续约**：在 iPhone 自带 **快捷指令 → 自动化 → 新建个人自动化** 中设置每 3 天凌晨连 Wi-Fi 自动执行：`开启 WireGuard → 等待 5 秒 → 调用 SideStore 刷新全部 App → 关闭 WireGuard`（关闭「运行前询问」）。
