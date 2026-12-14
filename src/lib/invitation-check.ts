// A non-redeemable fingerprint the sender and recipient can compare before
// accepting. The server is still responsible for validating the actual token.
export async function inviteCheckCode(token: string): Promise<string> {
  if (!/^[a-f0-9]{64}$/.test(token)) throw Error("邀请链接格式无效");
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
  const hex = Array.from(new Uint8Array(digest, 0, 5), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("").toUpperCase();
  return hex.slice(0, 5) + "-" + hex.slice(5);
}
