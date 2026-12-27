import js from "@eslint/js";
import ts from "typescript-eslint";
import globals from "globals";
import hooks from "eslint-plugin-react-hooks";
export default ts.config(
  { ignores: ["**/dist/**", "node_modules/**", ".tmp-build/**", ".github/**", "android/**/build/**", "android/app/src/main/assets/**", "supabase/functions/**", ".agents/**", "src/components/glass/vendor/**", "scripts/visual-compare/**", "openjiuwen-competition/**", "ui-compare/**", "agent-server/**"] },
  js.configs.recommended,
  ...ts.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    plugins: { "react-hooks": hooks },
    rules: hooks.configs.recommended.rules,
  },
  {
    // 本地 Playwright / 构建脚本同时使用 Node 与浏览器上下文。
    files: ["scripts/**/*.mjs"],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
  },
);
