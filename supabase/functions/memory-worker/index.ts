import { createClient } from "supabase-js";
import { createLLMProvider } from "../_shared/llm.ts";
import { runMemoryBatch } from "../_shared/memory/extraction-worker.ts";
// User JWT alone never authorizes this machine-only endpoint.
Deno.serve(async (req) => {
  if (req.method !== "POST") return new Response(null, { status: 405 });
  const secret = Deno.env.get("MEMORY_WORKER_SECRET"),
    provided = req.headers.get("x-memory-secret") ?? "";
  if (!secret) return new Response(null, { status: 503 });
  const hash = async (value: string) =>
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)),
    );
  const [a, b] = await Promise.all([hash(secret), hash(provided)]);
  let mismatch = 0;
  for (let i = 0; i < a.length; i++) mismatch |= a[i] ^ b[i];
  if (mismatch) return new Response(null, { status: 401 });
  const url = Deno.env.get("SUPABASE_URL"),
    key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!url || !key) return new Response(null, { status: 503 });
  try {
    return Response.json(
      await runMemoryBatch(
        createClient(url, key, {
          auth: { persistSession: false, autoRefreshToken: false },
        }),
        createLLMProvider,
      ),
    );
  } catch {
    return Response.json({ code: "QUEUE_UNAVAILABLE" }, { status: 503 });
  }
});
