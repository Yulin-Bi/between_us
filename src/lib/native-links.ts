const releaseScheme = "com.zhijian.between.tokyo";
const nativeScheme = import.meta.env.VITE_NATIVE_SCHEME === `${releaseScheme}.debug`
  ? `${releaseScheme}.debug`
  : releaseScheme;
export const nativeAuthRedirect = `${nativeScheme}://auth/callback`;

// Only known routes; external links never supply an authenticated session.
export function nativeLinkTarget(raw: string): { path: string; emailCallback?: "returned" | "error" } | null {
  let url: URL;
  try { url = new URL(raw); } catch { return null; }
  if (url.protocol !== `${nativeScheme}:` || url.username || url.password || url.port) return null;
  if (url.hostname === "auth" && url.pathname === "/callback") {
    const fragment = new URLSearchParams(url.hash.slice(1));
    return { path: "/login", emailCallback: url.searchParams.has("error") || fragment.has("error") ? "error" : "returned" };
  }
  if (url.hostname === "join" && (url.pathname === "" || url.pathname === "/") && !url.search && /^#[a-f0-9]{64}$/.test(url.hash)) {
    return { path: "/join" + url.hash };
  }
  return null;
}

export function invitationLink(token: string, native: boolean, origin: string) {
  const webBase = import.meta.env.VITE_PUBLIC_WEB_URL;
  if (webBase) return webBase + "/join#" + token;
  return (native ? `${nativeScheme}://join` : origin + "/join") + "#" + token;
}
