import { test, expect } from '@playwright/test';
test('真实账号昵称和预设头像保存后持久化',async({page})=>{
  await page.goto('/welcome');
  await page.getByLabel('邮箱',{exact:true}).fill(process.env.E2E_A_EMAIL!);
  await page.getByLabel('密码',{exact:true}).fill(process.env.E2E_A_PASSWORD!);
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page).toHaveURL(/\/spaces$/,{timeout:20000});
  await page.goto('/settings');
  const edit=page.getByRole('button',{name:'编辑',exact:true});
  await expect(edit).toBeEnabled({timeout:20000});
  await edit.click();
  const original=await page.getByLabel('昵称',{exact:true}).inputValue();
  const originalAvatar=await page.locator('.avatar-picker [aria-pressed="true"]').getAttribute('aria-label');
  try {
    await page.getByLabel('昵称',{exact:true}).fill('验收小兔');
    await page.getByRole('button',{name:'头像 3',exact:true}).click();
    await page.getByRole('button',{name:'保存资料'}).click();
    await expect(page.getByRole('status')).toHaveText('资料已保存',{timeout:20000});
    await page.reload();
    await expect(page.getByRole('heading',{name:'验收小兔'})).toBeVisible({timeout:20000});
    await expect(page.locator('.cartoon-avatar')).toHaveText('🐰');
  } finally {
    if(!await page.getByLabel('昵称',{exact:true}).isVisible()) await edit.click();
    await page.getByLabel('昵称',{exact:true}).fill(original);
    await page.getByRole('button',{name:originalAvatar!,exact:true}).click();
    await page.getByRole('button',{name:'保存资料'}).click();
    await expect(page.getByRole('status')).toHaveText('资料已保存',{timeout:20000});
  }
});
