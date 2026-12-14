import type { SupabaseClient } from "@supabase/supabase-js";

let active: string | null = null;
let generation = 0;

export function setSessionOwner(owner: string | null) {
  if (active === owner) return false;
  const leavingAccount = active !== null;
  active = owner;
  generation++;
  return leavingAccount;
}

export function isCurrentUser(owner: string | null) {
  return !!owner && owner === active;
}

// Bind the actual request to the initiating identity, even when auth storage
// changes between awaiting a session and PostgREST preparing its request.
export async function forOwner<T>(
  client: SupabaseClient,
  owner: string | null,
  request: PromiseLike<T> & { setHeader(name: string, value: string): unknown },
): Promise<T> {
  const epoch = generation;
  if (!owner || !isCurrentUser(owner)) throw Error("账号已切换，请重新操作。");
  const { data: { session } } = await client.auth.getSession();
  if (epoch !== generation || !isCurrentUser(owner) || session?.user.id !== owner)
    throw Error("登录状态已变化，请重新操作。");
  request.setHeader("Authorization", "Bearer " + session.access_token);
  request.setHeader("x-expected-user-id", owner);
  const response = await request;
  if (epoch !== generation) throw Error("账号已切换。");
  return response;
}
