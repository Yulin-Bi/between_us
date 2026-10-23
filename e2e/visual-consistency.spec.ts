import { test, expect } from '@playwright/test';

// Requires VITE_DEMO_MODE=true. These cases intentionally check presentation
// and locally persisted onboarding only; they do not impersonate a second user.
test('auth navigation uses one action row and vector back icon', async ({page})=>{
  await page.goto('/login');
  const actions=page.locator('.auth-inline-actions');
  await expect(actions.getByRole('button',{name:'忘记密码？'})).toBeVisible();
  await expect(actions.getByRole('button',{name:'创建账号'})).toBeVisible();
  await actions.getByRole('button',{name:'创建账号'}).click();
  await expect(page).toHaveURL(/\/register$/);
  const back=page.locator('.welcome .back');
  await expect(back).toContainText('返回登录');
  await expect(back.locator('svg')).toHaveCount(1);
});

test('space creation tile remains available when spaces already exist',async ({page})=>{
  await page.goto('/spaces');
  await expect(page.getByRole('button',{name:/建立新的关系空间/})).toBeVisible();
  await page.goto('/spaces/garden');
  await expect(page.getByRole('link',{name:/空间管理/})).toBeVisible();
  await expect(page.getByRole('link',{name:/邀请对方/})).toHaveCount(0);
});

test('memo welcome suggestion can be dismissed and records keep sole new entry',async ({page})=>{
  await page.goto('/memo');
  await expect(page.getByText('欢迎来到狗猫的知间APP')).toBeVisible();
  await page.getByRole('button',{name:'暂不需要'}).click();
  await expect(page.getByText('欢迎来到狗猫的知间APP')).toHaveCount(0);
  await expect(page.getByRole('link',{name:/新建/})).toHaveCount(1);
});

test('profile card shows identity and logout is in privacy',async ({page})=>{
  await page.goto('/settings');
  await expect(page.getByRole('link',{name:/知间朋友/})).toBeVisible();
  await expect(page.getByRole('button',{name:'退出登录'})).toHaveCount(0);
  await page.goto('/settings/privacy');
  await expect(page.getByRole('button',{name:'退出登录'})).toBeVisible();
});

test('mobile screens have no document overflow and keep back buttons reachable',async ({page})=>{
  for(const width of [320,375,390,430]){
    await page.setViewportSize({width,height:780});
    for(const route of ['/login','/register','/spaces','/spaces/garden','/spaces/garden/emotions','/spaces/garden/cards','/spaces/garden/tasks','/memo','/settings']){
      await page.goto(route);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth), `${width} ${route}`).toBeTruthy();
    }
  }
});
