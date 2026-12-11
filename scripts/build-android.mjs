import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

const variant = process.argv[2];
if (variant !== "debug" && variant !== "release")
  throw Error("Choose debug or release.");

const windows = process.platform === "win32";
const defaultSdk = windows
  ? join(process.env.LOCALAPPDATA ?? homedir(), "Android", "Sdk")
  : process.platform === "darwin"
    ? join(homedir(), "Library", "Android", "sdk")
    : join(homedir(), "Android", "Sdk");
const tools = join(
  process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT || defaultSdk,
  "build-tools",
);
const signer =
  existsSync(tools) &&
  readdirSync(tools)
    .filter((version) => /^\d+\.\d+\.\d+$/.test(version))
    .sort((a, b) => b.localeCompare(a, "en", { numeric: true }))
    .map((version) => join(tools, version, "lib", "apksigner.jar"))
    .find(existsSync);
if (!signer)
  throw Error(
    "Install Android SDK Build Tools or set ANDROID_HOME before packaging.",
  );
if (variant === "release" && !existsSync("android/keystore.properties")) {
  throw Error("Release signing requires android/keystore.properties.");
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: "inherit", ...options });
  if (result.error) throw result.error;
  if (result.status !== 0)
    throw Error(`${command} failed (${result.status ?? result.signal})`);
}

const nativeScheme = `com.zhijian.between.tokyo${variant === "debug" ? ".debug" : ""}`;
run(process.execPath, [process.env.npm_execpath, "run", "android:sync"], {
  env: { ...process.env, VITE_NATIVE_SCHEME: nativeScheme },
});

const task = variant === "release" ? "assembleRelease" : "assembleDebug";
if (windows)
  run("cmd.exe", ["/d", "/c", "gradlew.bat", task], { cwd: "android" });
else run("sh", ["gradlew", task], { cwd: "android" });

const apk = resolve(
  "android",
  "app",
  "build",
  "outputs",
  "apk",
  variant,
  `app-${variant}.apk`,
);
const java = process.env.JAVA_HOME
  ? join(process.env.JAVA_HOME, "bin", windows ? "java.exe" : "java")
  : "java";
run(java, ["-jar", signer, "verify", "--print-certs", apk]);
mkdirSync("apk", { recursive: true });
const destination = join("apk", `zhijian-zhijianapp-online-${variant}.apk`);
copyFileSync(apk, destination);
console.log(`Verified APK: ${destination}`);
