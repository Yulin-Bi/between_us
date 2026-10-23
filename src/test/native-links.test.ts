import { expect, it } from "vitest";
import { invitationLink, nativeAuthRedirect, nativeLinkTarget } from "../lib/native-links";

it("returns to password login without importing a callback session or redirect", () => {
  expect(nativeLinkTarget(nativeAuthRedirect + "#access_token=secret&refresh_token=secret&next=https://evil.test")).toEqual({ path: "/login", emailCallback: "returned" });
  expect(nativeLinkTarget(nativeAuthRedirect + "?error=access_denied")).toEqual({ path: "/login", emailCallback: "error" });
  expect(nativeLinkTarget(nativeAuthRedirect + "#error=access_denied")).toEqual({ path: "/login", emailCallback: "error" });
});
it("routes a native invitation through the same authenticated join screen", () => {
  const token = "a".repeat(64);
  expect(nativeLinkTarget(invitationLink(token, true, "https://localhost"))).toEqual({ path: "/join#" + token });
  expect(invitationLink(token, false, "http://localhost:5173")).toBe("http://localhost:5173/join#" + token);
});
it("rejects unrelated schemes, credentials, arbitrary routes and malformed invites", () => {
  for (const url of ["https://auth/callback", "com.zhijian.between.tokyo://evil/callback", "com.zhijian.between.tokyo://auth/other", "com.zhijian.between.tokyo://user@auth/callback", "com.zhijian.between.tokyo://join#bad", "com.zhijian.between.tokyo://join?next=bad#" + "a".repeat(64)]) {
    expect(nativeLinkTarget(url)).toBeNull();
  }
});
