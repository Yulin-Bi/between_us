/**
 * Generates a SideStore / AltStore v2 compatible source JSON manifest
 * (`sidestore-source.json`) so iOS users can add the source URL once and
 * install / auto-refresh / update the unsigned IPA with zero Mac required.
 */
import { existsSync, mkdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (!arg.startsWith("--")) continue;
    const key = arg.slice(2);
    const next = argv[i + 1];
    if (next && !next.startsWith("--")) {
      out[key] = next;
      i += 1;
    } else {
      out[key] = "true";
    }
  }
  return out;
}

const args = parseArgs(process.argv.slice(2));
const bundleId = args.bundleId || process.env.IOS_BUNDLE_ID || "com.zhijian.between.tokyo";
const version = args.version || process.env.IOS_VERSION_NAME || "1.0.1";
const buildVersion = args.buildVersion || process.env.IOS_BUILD_NUMBER || "1";
const downloadURL =
  args.downloadUrl ||
  process.env.SIDESTORE_DOWNLOAD_URL ||
  "https://zhijianapp.online/downloads/zhijian-ios.ipa";
const iconURL =
  args.iconUrl ||
  process.env.SIDESTORE_ICON_URL ||
  "https://zhijianapp.online/downloads/zhijian-icon-1024.png";
const ipaPath = args.ipaPath || process.env.IOS_IPA_PATH || "";
const sizeArg = Number.parseInt(args.size || process.env.IOS_IPA_SIZE || "0", 10);
const size =
  sizeArg > 0
    ? sizeArg
    : ipaPath && existsSync(ipaPath)
      ? statSync(ipaPath).size
      : 0;
const date = args.date || new Date().toISOString().slice(0, 10);
const description =
  args.notes ||
  process.env.IOS_RELEASE_NOTES ||
  "知间 iOS 客户端（GitHub Actions 云端无 Mac 构建），与网页版及 Android 客户端数据实时互通。";
const outFile = resolve(args.out || "sidestore-source.json");

const source = {
  name: "知间 Between Us",
  identifier: `${bundleId}.source`,
  subtitle: "个人陪伴与双人隐私协作智能体客户端",
  description:
    "知间（Between Us）官方 SideStore / AltStore 订阅源。添加后可一键安装并在 SideStore 内自动续签与更新。",
  iconURL,
  headerURL: iconURL,
  website: "https://zhijianapp.online",
  tintColor: "#365C49",
  featuredApps: [bundleId],
  apps: [
    {
      name: "知间",
      bundleIdentifier: bundleId,
      developerName: "Between Us",
      subtitle: "个人备忘、长期记忆与双人隐私协商助手",
      localizedDescription:
        "知间（Between Us）是一款面向个人生活记录与双人关系协同的智能体应用。支持私人助手 Mango、pgvector 双域长期记忆、待办确认卡片与双人隐私保护协商，与网页版及 Android 端实时同步。",
      iconURL,
      tintColor: "#365C49",
      category: "lifestyle",
      version,
      versionDate: date,
      versionDescription: description,
      downloadURL,
      size,
      versions: [
        {
          version,
          buildVersion,
          date,
          localizedDescription: description,
          downloadURL,
          size,
          minOSVersion: "15.0",
        },
      ],
      appPermissions: {
        entitlements: [],
        privacy: {
          NSPhotoLibraryUsageDescription: "用于选择头像或保存导出的个人数据文件。",
          NSPhotoLibraryAddUsageDescription: "用于保存图片或个人记录文件到相册。",
        },
      },
    },
  ],
  news: [
    {
      identifier: `zhijian-ios-${version}-${buildVersion}`,
      title: `知间 iOS ${version} 已就绪`,
      caption: "支持 SideStore / AltStore 一键安装与自动续签，与网页版数据实时互通。",
      date,
      tintColor: "#365C49",
      appID: bundleId,
      notify: false,
    },
  ],
};

mkdirSync(dirname(outFile), { recursive: true });
writeFileSync(outFile, JSON.stringify(source, null, 2) + "\n", "utf8");
console.log(`Generated SideStore source -> ${outFile} (version=${version}+${buildVersion}, size=${size})`);
