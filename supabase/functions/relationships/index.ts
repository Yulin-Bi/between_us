import { z } from "zod";
import { serve, dbError } from "../_shared/http.ts";
const id = z.uuid();
const schema = z.discriminatedUnion("action", [
  z
    .object({
      action: z.literal("create"),
      name: z.string().trim().min(1).max(40),
      type: z.enum([
        "couple",
        "friend",
        "roommate",
        "family",
        "partner",
        "custom",
      ]),
    })
    .strict(),
  z.object({ action: z.literal("invite"), relationshipId: id }).strict(),
  z
    .object({
      action: z.literal("accept"),
      token: z.string().regex(/^[a-f0-9]{64}$/),
    })
    .strict(),
  z
    .object({ action: z.enum(["revoke-invite", "leave"]), relationshipId: id })
    .strict(),
]);
async function hash(value: string) {
  return Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)),
    ),
    (b) => b.toString(16).padStart(2, "0"),
  ).join("");
}
serve(async (req, ctx) => {
  const input = schema.parse(await req.json());
  let token: string | undefined;
  let payload: Record<string, unknown> = { ...input };
  if (input.action === "invite") {
    token = Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) =>
      b.toString(16).padStart(2, "0"),
    ).join("");
    payload = {
      relationshipId: input.relationshipId,
      tokenHash: await hash(token),
    };
  }
  if (input.action === "accept")
    payload = { tokenHash: await hash(input.token) };
  const { data, error } = await ctx.supabase.rpc("relationship_action", {
    action: input.action,
    payload,
  });
  if (error) dbError(error.message);
  return Response.json({ ...data, ...(token ? { token } : {}) });
});
