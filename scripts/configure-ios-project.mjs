/**
 * Post-processes the generated Capacitor iOS project so macOS CI builds produce
 * a clean, self-contained IPA ready for SideStore / AltStore self-signing:
 *   1. Sets CFBundleDisplayName, version/build numbers, custom URL scheme
 *      (`com.zhijian.between.tokyo://`), encryption flag, and photo/camera copy.
 *   2. Generates a 1024x1024 opaque iOS AppIcon PNG from `scripts/android-art/app-icon-cream-1024.png`.
 *   3. Syncs bundle ID and marketing/build version in `project.pbxproj`.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import sharp from "sharp";

const APP_ID = process.env.IOS_BUNDLE_ID?.trim() || "com.zhijian.between.tokyo";
const DISPLAY_NAME = process.env.IOS_DISPLAY_NAME?.trim() || "知间";
const VERSION_NAME = process.env.IOS_VERSION_NAME?.trim() || "1.0.1";
const BUILD_NUMBER = process.env.IOS_BUILD_NUMBER?.trim() || "1";

const IOS_APP_DIR = resolve("ios/App/App");
const PLIST_PATH = resolve(IOS_APP_DIR, "Info.plist");
const PBXPROJ_PATH = resolve("ios/App/App.xcodeproj/project.pbxproj");
const ICON_SRC = resolve("scripts/android-art/app-icon-cream-1024.png");
const ICON_SET_DIR = resolve(IOS_APP_DIR, "Assets.xcassets/AppIcon.appiconset");

function escapeXml(value) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function upsertPlistString(plist, key, value) {
  const escaped = escapeXml(value);
  const re = new RegExp(`(<key>${key}</key>\\s*<string>)([\\s\\S]*?)(</string>)`);
  if (re.test(plist)) {
    return plist.replace(re, `$1${escaped}$3`);
  }
  return plist.replace(
    "</dict>\n</plist>",
    `\t<key>${key}</key>\n\t<string>${escaped}</string>\n</dict>\n</plist>`,
  );
}

function upsertPlistBool(plist, key, value) {
  const tag = value ? "<true/>" : "<false/>";
  const re = new RegExp(`(<key>${key}</key>\\s*)(?:<true\\s*/>|<false\\s*/>)`);
  if (re.test(plist)) {
    return plist.replace(re, `$1${tag}`);
  }
  return plist.replace(
    "</dict>\n</plist>",
    `\t<key>${key}</key>\n\t${tag}\n</dict>\n</plist>`,
  );
}

function ensureUrlScheme(plist, scheme) {
  if (plist.includes(`<string>${scheme}</string>`)) {
    return plist;
  }
  const block = [
    "\t<key>CFBundleURLTypes</key>",
    "\t<array>",
    "\t\t<dict>",
    "\t\t\t<key>CFBundleURLName</key>",
    `\t\t\t<string>${escapeXml(scheme)}</string>`,
    "\t\t\t<key>CFBundleURLSchemes</key>",
    "\t\t\t<array>",
    `\t\t\t\t<string>${escapeXml(scheme)}</string>`,
    "\t\t\t</array>",
    "\t\t</dict>",
    "\t</array>",
  ].join("\n");

  if (plist.includes("<key>CFBundleURLTypes</key>")) {
    return plist.replace(
      /<key>CFBundleURLTypes<\/key>\s*<array>[\s\S]*?<\/array>/,
      block,
    );
  }
  return plist.replace("</dict>\n</plist>", `${block}\n</dict>\n</plist>`);
}

function patchInfoPlist() {
  if (!existsSync(PLIST_PATH)) {
    throw new Error(`Missing iOS Info.plist at ${PLIST_PATH}. Run "npx cap add ios" first.`);
  }
  let plist = readFileSync(PLIST_PATH, "utf8").replaceAll("\r\n", "\n");
  plist = upsertPlistString(plist, "CFBundleDisplayName", DISPLAY_NAME);
  plist = upsertPlistString(plist, "CFBundleShortVersionString", VERSION_NAME);
  plist = upsertPlistString(plist, "CFBundleVersion", BUILD_NUMBER);
  plist = upsertPlistBool(plist, "ITSAppUsesNonExemptEncryption", false);
  plist = upsertPlistString(
    plist,
    "NSPhotoLibraryUsageDescription",
    "用于选择头像或保存导出的个人数据文件。",
  );
  plist = upsertPlistString(
    plist,
    "NSPhotoLibraryAddUsageDescription",
    "用于保存图片或个人记录文件到相册。",
  );
  plist = ensureUrlScheme(plist, APP_ID);
  writeFileSync(PLIST_PATH, plist, "utf8");
  console.log(`Patched Info.plist (${DISPLAY_NAME} ${VERSION_NAME} / ${BUILD_NUMBER}, scheme=${APP_ID})`);
}

function patchPbxproj() {
  if (!existsSync(PBXPROJ_PATH)) {
    throw new Error(`Missing Xcode project at ${PBXPROJ_PATH}`);
  }
  let pbx = readFileSync(PBXPROJ_PATH, "utf8");
  pbx = pbx.replace(
    /PRODUCT_BUNDLE_IDENTIFIER = [^;]+;/g,
    `PRODUCT_BUNDLE_IDENTIFIER = ${APP_ID};`,
  );
  pbx = pbx.replace(
    /MARKETING_VERSION = [^;]+;/g,
    `MARKETING_VERSION = ${VERSION_NAME};`,
  );
  pbx = pbx.replace(
    /CURRENT_PROJECT_VERSION = [^;]+;/g,
    `CURRENT_PROJECT_VERSION = ${BUILD_NUMBER};`,
  );
  writeFileSync(PBXPROJ_PATH, pbx, "utf8");
  console.log(`Patched project.pbxproj (bundle=${APP_ID}, version=${VERSION_NAME}, build=${BUILD_NUMBER})`);
}

async function generateOpaqueIcon() {
  if (!existsSync(ICON_SRC)) {
    throw new Error(`Missing source icon at ${ICON_SRC}`);
  }
  mkdirSync(ICON_SET_DIR, { recursive: true });
  const targetIcon = resolve(ICON_SET_DIR, "AppIcon-512@2x.png");
  // iOS App Icons must be opaque 1024x1024 PNGs (no alpha channel).
  await sharp(ICON_SRC)
    .resize(1024, 1024, { fit: "cover" })
    .flatten({ background: "#F8F7F2" })
    .png()
    .toFile(targetIcon);

  const contents = {
    images: [
      {
        filename: "AppIcon-512@2x.png",
        idiom: "universal",
        platform: "ios",
        size: "1024x1024",
      },
    ],
    info: {
      author: "xcode",
      version: 1,
    },
  };
  writeFileSync(
    resolve(ICON_SET_DIR, "Contents.json"),
    JSON.stringify(contents, null, 2) + "\n",
    "utf8",
  );
  console.log(`Generated opaque 1024x1024 iOS AppIcon -> ${targetIcon}`);
}

await generateOpaqueIcon();
patchInfoPlist();
patchPbxproj();
