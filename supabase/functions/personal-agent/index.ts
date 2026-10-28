import { serve } from "../_shared/http.ts";
import { createLLMProvider } from "../_shared/llm.ts";
import { handlePersonalChat } from "./handler.ts";

serve((req, ctx) =>
  handlePersonalChat(req, {
    ownerId: ctx.userClaims!.id,
    user: ctx.supabase,
    admin: ctx.supabaseAdmin,
    provider: createLLMProvider,
  }),
);
