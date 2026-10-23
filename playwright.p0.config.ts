import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir:'./e2e-p0',
  use:{baseURL:'http://127.0.0.1:5176',headless:true},
  webServer:{
    command:'npm run dev -- --port 5176 --strictPort',
    url:'http://127.0.0.1:5176', reuseExistingServer:false,
    env:{VITE_DEMO_MODE:'false',VITE_SUPABASE_URL:'https://p0-fixture.supabase.co',VITE_SUPABASE_PUBLISHABLE_KEY:'test-publishable-key'},
  },
  projects:[{name:'mobile',use:{viewport:{width:390,height:844}}},{name:'desktop',use:{viewport:{width:1440,height:900}}}],
});
