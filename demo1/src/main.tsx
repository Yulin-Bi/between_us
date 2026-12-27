import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "./app/app";
// 与正式前端共用同一套样式模块（demo 不再维护第二套 CSS）。
import "./styles/index.css";
// 信纸字体：正式端按需加载，演示端页面少，直接静态引入。
import "./styles/foundation/fonts.css";
// 仅存于演示端的少量装饰（顶部演示提示条等）。
import "./styles/demo.css";
// 宣传演示专用排版（一起决定的流程卡片等），仓库内 demo 也会引入但无副作用。
import "./styles/demo-promo.css";
import "./styles/demo1-art.css";
import { restoreAppearance } from "./features/auth/appearance";
import { seedPromoStorage } from "./features/demo/promo-data";
seedPromoStorage();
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
