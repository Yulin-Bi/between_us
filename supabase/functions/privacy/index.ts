import { z } from "zod";
import { serve, dbError } from "../_shared/http.ts";
serve(async (req, ctx) => {
  z.object({ action: z.literal("erase-private"), confirm: z.literal(true) })
    .strict()
    .parse(await req.json());
  const { error } = await ctx.supabase.rpc("erase_private_data");
  if (error) dbError(error.message);
  return Response.json({ deleted: true });
});
