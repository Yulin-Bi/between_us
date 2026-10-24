import { expect, it } from "vitest";
import { invitationLink, nativeAuthRedirect, nativeLinkTarget } from "../lib/native-links";

it("returns to password login without importing a callback session or redirect", () => {
  expect(nativeLinkTarget(nativeAuthRedirect + "#access_token=secret&refresh_token=secret&next=https://evil.test")).toEqual({ path: "/login", emailCallback: "returned" });
  expect(nativeLinkTarget(nativeAuthRedirect + "?error=access_denied")).toEqual({ path: "/login", emailCallback: "error" });
  expect(nativeLinkTarget(nativeAuthRedirect + "#error=access_denied")).toEqual({ path: "/login", emailCallback: "error" });
});
it("routes a native invitation through the same authenticated join screen", () => {
  const token = "a".repeat(64);
  // Deep links still parse through the scheme handler.
  expect(nativeLinkTarget("com.zhijian.between.tokyo://join#" + token)).toEqual({ path: "/join#" + token });
  // With VITE_PUBLIC_WEB_URL set, all invitation links point to the public web URL.
  expect(invitationLink(token, true, "https://localhost")).toMatch(/\/join#[a-f0-9]{64}$/);
  expect(invitationLink(token, false, "http://localhost:5173")).toMatch(/\/join#[a-f0-9]{64}$/);
});
it("rejects unrelated schemes, credentials, arbitrary routes and malformed invites", () => {
  for (const url of ["https://auth/callback", "com.zhijian.between.tokyo://evil/callback", "com.zhijian.between.tokyo://auth/other", "com.zhijian.between.tokyo://user@auth/callback", "com.zhijian.between.tokyo://join#bad", "com.zhijian.between.tokyo://join?next=bad#" + "a".repeat(64)]) {
    expect(nativeLinkTarget(url)).toBeNull();
  }
});
