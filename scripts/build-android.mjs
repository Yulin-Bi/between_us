import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";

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
  return result.stdout;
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

// Don't let a successful Gradle invocation publish an old front-end bundle.
const metadata = JSON.parse(readFileSync(join(dirname(apk), "output-metadata.json"), "utf8"));
const output = metadata.elements.find((item) => item.outputFile === `app-${variant}.apk`);
if (!output || metadata.applicationId !== nativeScheme || metadata.variantName !== variant)
  throw Error("Unexpected Android variant or application ID.");
const index = readFileSync("dist/index.html", "utf8");
const entry = index.match(/src="\/(assets\/index-[\w-]+\.js)"/)?.[1];
if (!entry || readFileSync("android/app/src/main/assets/public/index.html", "utf8") !== index)
  throw Error("The Android web entry is out of sync with dist.");
const jar = process.env.JAVA_HOME
  ? join(process.env.JAVA_HOME, "bin", windows ? "jar.exe" : "jar")
  : "jar";
const entries = run(jar, ["--list", "--file", apk], {
  stdio: ["ignore", "pipe", "inherit"], encoding: "utf8", maxBuffer: 16 * 1024 * 1024,
}).split(/\r?\n/);
const webEntries = entries.filter((name) => /^assets\/public\/assets\/index-[\w-]+\.js$/.test(name));
if (webEntries.length !== 1 || webEntries[0] !== "assets/public/" + entry)
  throw Error("The packaged APK does not contain the current web entry.");

const digest = (path) => createHash("sha256").update(readFileSync(path)).digest("hex");
const sha256 = digest(apk);
const directory = join("apk", "current", variant);
const file = `zhijian-${variant}.apk`;
const destination = join(directory, file);
const manifest = join(directory, "manifest.json");
const staging = destination + "." + process.pid + ".tmp";
const marker = manifest + "." + process.pid + ".tmp";
mkdirSync(directory, { recursive: true });
copyFileSync(apk, staging);
if (digest(staging) !== sha256) throw Error("APK copy failed its checksum.");
writeFileSync(marker, JSON.stringify({
  file, sha256, variant, applicationId: metadata.applicationId,
  versionName: output.versionName, versionCode: output.versionCode,
  webEntry: entry, builtAt: new Date().toISOString(),
}, null, 2) + "\n");
// Publish the manifest last. An interrupted update cannot pass the install
// checksum with a manifest pointing at the wrong build.
renameSync(staging, destination);
renameSync(marker, manifest);
console.log(`Verified APK: ${destination}\nSHA-256: ${sha256}\nManifest: ${manifest}`);
