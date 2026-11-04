import { test, expect, type Page } from "@playwright/test";
test("真实备忘保存失败保留草稿、A/B隔离及完成持久化",async({browser})=>{
  const contexts=await Promise.all([browser.newContext(),browser.newContext()]);
  const [a,b]=await Promise.all(contexts.map(context=>context.newPage()));
  const login=async(page:Page,label:string)=>{
    await page.goto('/welcome');
    await page.getByLabel('邮箱',{exact:true}).fill(process.env[`E2E_${label}_EMAIL`]!);
    await page.getByLabel('密码',{exact:true}).fill(process.env[`E2E_${label}_PASSWORD`]!);
    await page.getByRole('button',{name:'登录',exact:true}).click();
    await expect(page).toHaveURL(/\/spaces$/,{timeout:20000});
  };
  try{
    await login(a,'A');await login(b,'B');
    await a.goto('/memo');
    const content='验收-个人备忘-'+Date.now();
    await a.getByRole('button',{name:'新增',exact:true}).click();
    await a.getByLabel('个人记录内容').fill(content);
    await a.route('**/rest/v1/personal_items*',route=>route.request().method()==='POST'?route.abort('failed'):route.continue());
    await a.getByRole('button',{name:'保存个人记录'}).click();
    await expect(a.getByRole('dialog').getByRole('alert')).toContainText('保存失败');
    await expect(a.getByLabel('个人记录内容')).toHaveValue(content);
    await a.unroute('**/rest/v1/personal_items*');
    await a.getByRole('button',{name:'保存个人记录'}).click();
    await expect(a.getByRole('dialog')).not.toBeVisible({timeout:20000});
    const row=a.locator('.personal-record').filter({hasText:content});
    await expect(row).toBeVisible();await row.getByRole('checkbox').click();
    await expect(row.getByRole('checkbox')).toBeChecked({timeout:20000});
    await expect(a.getByText('正在保存，请稍候…')).not.toBeVisible({timeout:20000});
    await a.reload();await expect(row.getByRole('checkbox')).toBeChecked();
    const id=await a.evaluate(async content=>{
      const path='/src/lib/client.ts';const {supabase}=await import(path);
      const result=await supabase.from('personal_items').select('id').eq('content',content).single();
      if(result.error)throw Error('QA lookup failed');return result.data.id as string;
    },content);
    await b.goto('/memo');
    await expect(b.getByText(content,{exact:true})).toHaveCount(0);
    const isolation=await b.evaluate(async id=>{
      const path='/src/lib/client.ts';const {supabase}=await import(path);
      const read=await supabase.from('personal_items').select('id').eq('id',id);
      const write=await supabase.from('personal_items').update({content:'forbidden'}).eq('id',id).select('id');
      return {read:read.data?.length,write:write.data?.length,readError:!!read.error,writeError:!!write.error};
    },id);
    expect(isolation).toEqual({read:0,write:0,readError:false,writeError:false});
    await a.setViewportSize({width:390,height:844});
    await a.screenshot({path:'docs/screenshots/personal-hub/live-memo-390.png',fullPage:true});
    a.once('dialog',dialog=>dialog.accept());await row.getByRole('button',{name:'删除'}).click();
    await expect(row).toHaveCount(0,{timeout:20000});
  } finally{await Promise.allSettled(contexts.map(context=>context.close()));}
});
