import type { SupabaseClient } from "@supabase/supabase-js";

let active: string | null = null;
let generation = 0;

export function setSessionOwner(owner: string | null) {
  if (active === owner) return false;
  const leavingAccount = active !== null;
  if (active) {
    try {
      sessionStorage.removeItem("assistant-model:" + active);
    } catch {
      // A restricted browser may disable storage. Tickets are also session-bound.
    }
  }
  active = owner;
  generation++;
  return leavingAccount;
}

export function isCurrentUser(owner: string | null) {
  return !!owner && owner === active;
}

// Capture before any confirmation or preflight. Returning to the same account
// after a logout must not revive a previous operation.
export function sessionGuard(owner: string | null) {
  const epoch = generation;
  return () => epoch === generation && isCurrentUser(owner);
}

export async function ownerSession(
  client: SupabaseClient,
  owner: string | null,
) {
  const current = sessionGuard(owner);
  if (!current()) throw Error("账号已切换，请重新操作。");
  const {
    data: { session },
  } = await client.auth.getSession();
  if (!current() || !session || session.user.id !== owner)
    throw Error("登录状态已变化，请重新操作。");
  return { current, token: session.access_token };
}

// Bind the actual request to the initiating identity, even when auth storage
// changes between awaiting a session and PostgREST preparing its request.
export async function forOwner<T>(
  client: SupabaseClient,
  owner: string | null,
  request: PromiseLike<T> & { setHeader(name: string, value: string): unknown },
): Promise<T> {
  if (!owner) throw Error("尚未登录。");
  const { current, token } = await ownerSession(client, owner);
  if (!current()) throw Error("账号已切换。");
  request.setHeader("Authorization", "Bearer " + token);
  request.setHeader("x-expected-user-id", owner);
  const response = await request;
  if (!current()) throw Error("账号已切换。");
  return response;
}
