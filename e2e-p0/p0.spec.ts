import { test, expect } from '@playwright/test';

const uid='40000000-0000-4000-8000-000000000001';
const rid='40000000-0000-4000-8000-000000000002';
test.beforeEach(async({page})=>{
  const user={id:uid,aud:'authenticated',role:'authenticated',email:'fixture@example.test',user_metadata:{zhijian_profile:{nickname:'保留昵称',avatar:6}},app_metadata:{provider:'email'},created_at:new Date().toISOString()};
  const expires=Math.floor(Date.now()/1000)+3600;
  const token=[{alg:'HS256',typ:'JWT'},{sub:uid,exp:expires,role:'authenticated'},'signature'].map(v=>Buffer.from(typeof v==='string'?v:JSON.stringify(v)).toString('base64url')).join('.');
  await page.addInitScript(({user,token,expires})=>{
    if(!localStorage.getItem('sb-p0-fixture-auth-token'))localStorage.setItem('sb-p0-fixture-auth-token',JSON.stringify({access_token:token,refresh_token:'fixture',expires_at:expires,expires_in:3600,token_type:'bearer',user}));
  },{user,token,expires});
  const invitations:{id:string;created_at:string;expires_at:string;used_at:null;revoked_at:string|null;status:string}[]=[];
  await page.routeWebSocket('wss://p0-fixture.supabase.co/**',ws=>ws.close());
  await page.route('https://p0-fixture.supabase.co/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    const json=(body:unknown)=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
    if(route.request().method()==='OPTIONS')return route.fulfill({status:204});
    if(path==='/auth/v1/user'){
      if(route.request().method()==='PUT')user.user_metadata=route.request().postDataJSON().data;
      return json(user);
    }
    if(path==='/rest/v1/relationships')return json([{id:rid,name:'测试空间',type:'friend'}]);
    if(path==='/rest/v1/relationship_members')return json([{user_id:uid}]);
    if(path==='/rest/v1/rpc/list_relationship_invites')return json(invitations);
    if(path==='/functions/v1/relationships'){
      const input=route.request().postDataJSON();
      if(input.action==='invite'){
        const expiry=new Date(Date.now()+86400000).toISOString();
        invitations.unshift({id:'40000000-0000-4000-8000-000000000003',created_at:new Date().toISOString(),expires_at:expiry,used_at:null,revoked_at:null,status:'pending'});
        return json({token:'a'.repeat(64),expiresAt:expiry});
      }
      if(input.action==='revoke-invite'){
        for(const invite of invitations){invite.status='revoked';invite.revoked_at=new Date().toISOString();}
        return json({});
      }
    }
    if(path.startsWith('/rest/v1/'))return json([]);
    return route.abort();
  });
});

test('avatar 7 loads and avatar 8 survives saving and reload',async({page})=>{
  let profileWrites=0;
  await page.route('**/rest/v1/profiles**',async route=>{profileWrites++;await route.fulfill({status:403,json:{message:'permission denied'}});});
  await page.goto('/settings/profile');
  await expect(page.getByLabel('昵称',{exact:true})).toHaveValue('保留昵称');
  await expect(page.getByRole('button',{name:'头像 7',exact:true})).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'头像 8',exact:true}).click();
  await page.getByRole('button',{name:'保存资料',exact:true}).click();
  await expect(page.getByRole('status')).toHaveText('资料已保存');
  await page.reload();
  await expect(page.getByRole('button',{name:'头像 8',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page.getByLabel('昵称',{exact:true})).toHaveValue('保留昵称');
  expect(profileWrites).toBe(0);
});

test('email quota is shown without replaying signup and survives reload cooldown',async({page})=>{
  let requests=0;
  await page.route('**/auth/v1/signup**',async route=>{requests++;await route.fulfill({status:429,json:{code:'over_email_send_rate_limit',msg:'email rate limit exceeded'}});});
  await page.goto('/register');
  await page.getByLabel('邮箱',{exact:true}).fill('fixture@example.test');
  await page.getByLabel('密码',{exact:true}).fill('test-password');
  await page.getByRole('button',{name:'注册',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('注册邮件发送额度已用完');
  await expect(page.getByRole('button',{name:/请稍候 \d+ 秒/})).toBeDisabled();
  await page.reload();
  await expect(page.getByRole('button',{name:/请稍候 \d+ 秒/})).toBeDisabled();
  expect(requests).toBe(1);
  await page.goto('/login');
  await expect(page.getByRole('button',{name:'登录',exact:true})).toBeEnabled();
});

test('invitation status and revoke action survive reload without storing the token',async({page})=>{
  await page.goto(`/spaces/${rid}/invite`);
  await expect(page.getByText('还没有发出过邀请。')).toBeVisible();
  await page.getByRole('button',{name:'生成一次性邀请',exact:true}).click();
  await expect(page.getByLabel('复制链接并自行发送给对方')).toHaveValue(/\/join#a{64}$/);
  await page.reload();
  await expect(page.getByText('待接受',{exact:true})).toBeVisible();
  await expect(page.getByLabel('复制链接并自行发送给对方')).toHaveCount(0);
  await page.getByRole('button',{name:'撤销未使用的邀请',exact:true}).click();
  await expect(page.getByText('已撤销',{exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByText('已撤销',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'撤销未使用的邀请',exact:true})).toBeDisabled();
  expect(await page.evaluate(()=>Object.values(localStorage).some(value=>value.includes('a'.repeat(64))))).toBe(false);
});
