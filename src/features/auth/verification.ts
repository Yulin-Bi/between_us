const pendingKey = "auth-pending-verification-v1";
const ttl = 10 * 60_000;

export function authDestination(value: unknown) {
  return typeof value === "string" && /^\/join#[a-f0-9]{64}$/.test(value)
    ? value
    : "/spaces";
}

// A hint for this tab and history entry only. The auth service still verifies
// the code. Never retain a password, OTP, session token or invitation here.
export function rememberVerification(entry: string, email: string) {
  try {
    sessionStorage.setItem(
      pendingKey,
      JSON.stringify({ entry, email, until: Date.now() + ttl }),
    );
  } catch {
    // The current form remains usable without persistence.
  }
}

export function forgetVerification() {
  try {
    sessionStorage.removeItem(pendingKey);
  } catch {
    // Storage may be disabled.
  }
}

export function pendingEmail(entry: string): string {
  try {
    const item = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null");
    if (
      item?.entry === entry &&
      typeof item.email === "string" &&
      /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(item.email) &&
      Number.isSafeInteger(item.until) &&
      item.until > Date.now() &&
      item.until <= Date.now() + ttl
    )
      return item.email;
  } catch {
    // Ignore malformed local hints.
  }
  forgetVerification();
  return "";
}
