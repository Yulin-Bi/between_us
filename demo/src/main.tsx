import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "./app/app";
import "./styles/native.css";
import "./styles/tokens.css";
import "./styles/brand.css";
import "./styles/relationships.css";
import "./styles/postcards.css";
import "./styles/journal.css";
import "./styles/assistant.css";
import "./styles/negotiation.css";
import "./styles/personal-hub.css";
import "./styles/reviews.css";
import "./styles/dogcat.css";
import "./styles/prototype.css";
import "./styles/v15.css";
import "./styles/polish.css";
import "./styles/v17.css";
import "./styles/v18.css";
import "./styles/welcome-letters.css";
import "./styles/letter-font.css";
import "./styles/postal-stamps.css";
import "./styles/assistant-chat.css";
import "./styles/memory.css";
import { restoreAppearance } from "./features/auth/appearance";
restoreAppearance();
const client = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, staleTime: 15000 },
    mutations: { retry: false },
  },
});
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
