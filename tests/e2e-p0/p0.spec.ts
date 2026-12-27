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
    if(path==='/rest/v1/rpc/space_directory')return json({
      spaces:[{id:rid,name:'测试空间',type:'friend'}],
      cards:{[rid]:{members:1,received:0,open:0,peerAvatar:null,alerts:0}},
    });
    if(path==='/rest/v1/rpc/space_member_profiles')return json([{user_id:uid,display_name:'保留昵称',avatar:6}]);
    if(path==='/rest/v1/relationship_members')return json([{user_id:uid}]);
    if(path==='/rest/v1/rpc/list_relationship_invites')return json(invitations);
    if(path==='/v1/relationships'){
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
  await page.getByRole('button',{name:'发送验证码',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('注册邮件发送额度已用完');
  await expect(page.getByRole('button',{name:/重发 \d+s/})).toBeDisabled();
  await page.reload();
  await expect(page.getByRole('button',{name:/重发 \d+s/})).toBeDisabled();
  expect(requests).toBe(1);
  await page.goto('/login');
  await expect(page.getByRole('button',{name:'登录',exact:true})).toBeEnabled();
});

test('invitation status and revoke action survive reload without storing the token',async({page})=>{
  await page.goto(`/spaces/${rid}/invite`);
  await expect(page.getByText('还没有发出过邀请。')).toBeVisible();
  await page.getByRole('button',{name:'生成一次性邀请',exact:true}).click();
  await expect(page.getByLabel('或复制邀请链接发送给对方')).toHaveValue(/\/join#a{64}$/);
  await page.reload();
  await expect(page.getByText('待接受',{exact:true})).toBeVisible();
  await expect(page.getByLabel('或复制邀请链接发送给对方')).toHaveCount(0);
  await page.getByRole('button',{name:'撤销未使用的邀请',exact:true}).click();
  await expect(page.getByText('已撤销',{exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByText('已撤销',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'撤销未使用的邀请',exact:true})).toBeDisabled();
  expect(await page.evaluate(()=>Object.values(localStorage).some(value=>value.includes('a'.repeat(64))))).toBe(false);
});

for (const scenario of ["memo", "deletion", "profile"] as const) {
  test("account switch clears " + scenario + " before any write", async ({ page, context }) => {
    const otherId="50000000-0000-4000-8000-000000000099";
    const exp=Math.floor(Date.now()/1000)+3600;
    const user={id:otherId,aud:"authenticated",role:"authenticated",email:"switched@example.test",
      user_metadata:{zhijian_profile:{nickname:"乙昵称",avatar:1}},app_metadata:{provider:"email"},created_at:new Date().toISOString()};
    const token=[{alg:"HS256",typ:"JWT"},{sub:otherId,exp,role:"authenticated"},"fixture"]
      .map(part=>Buffer.from(JSON.stringify(part)).toString("base64url")).join(".");
    let release!: () => void;
    const pending = new Promise<void>(resolve => {release=resolve;});
    let checked=false;
    if(scenario==="profile"){
      await page.route("**/rest/v1/rpc/check_nickname_available",async route=>{
        if(route.request().method()!=="POST") return route.fallback();
        checked=true;
        await pending;
        await route.fulfill({json:{available:true}});
      });
      await page.route("**/auth/v1/user",r=>r.request().headers().authorization==="Bearer "+token
        ? r.fulfill({json:user}) : r.fallback());
    }
    const writes:string[]=[];
    page.on("request",r=>{
      if(r.method()==="PUT" && r.url().endsWith("/auth/v1/user")) writes.push(r.url());
      if(r.method()==="POST" && /\/(personal_items|request_account_deletion)(\?|$)/.test(r.url())) writes.push(r.url());
    });
    await page.goto(scenario==="memo"?"/memo/new":scenario==="profile"?"/settings/profile":"/settings/privacy");
    const input=page.getByLabel("个人记录内容");
    const nick = page.getByLabel("昵称",{exact:true});
    if(scenario==="profile"){
      await expect(nick).toHaveValue("保留昵称");
      await nick.fill("甲更新");
      await page.getByRole("button",{name:"保存资料",exact:true}).click();
      await expect.poll(()=>checked).toBe(true);
    } else if(scenario==="memo")await input.fill("仅属于第一个账号的草稿");
    else {
      await page.getByText("删除私人数据并注销").click();
      await expect(page.getByRole("dialog")).toBeVisible();
    }
    const tab=await context.newPage();
    await tab.routeWebSocket("wss://p0-fixture.supabase.co/**",s=>s.close());
    await tab.route("https://p0-fixture.supabase.co/**",r=>{
      const p=new URL(r.request().url()).pathname;
      if(r.request().method()==="OPTIONS")return r.fulfill({status:204});
      if(p==="/auth/v1/token")return r.fulfill({json:{user,access_token:token,refresh_token:"fixture",
        token_type:"bearer",expires_in:3600,expires_at:exp}});
      if(p==="/rest/v1/rpc/space_directory")return r.fulfill({json:{spaces:[],cards:{}}});
      return r.fulfill({json:p==="/auth/v1/user"?user:[]});
    });
    await tab.goto("/login");
    await tab.getByLabel("邮箱",{exact:true}).fill(user.email);
    await tab.getByLabel("密码",{exact:true}).fill("test-password");
    await tab.getByRole("button",{name:"登录",exact:true}).click();
    await expect(tab).toHaveURL(/\/spaces$/);
    await page.bringToFront();
    if(scenario==="profile"){
      await expect(nick).toHaveValue("乙昵称");
      const checkedResponse = page.waitForResponse("**/rest/v1/rpc/check_nickname_available");
      release();
      await (await checkedResponse).finished();
      await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
      await expect(nick).toHaveValue("乙昵称");
    } else if(scenario==="memo")await expect(input).toHaveValue("");
    else await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(writes).toEqual([]);
  });
}
test("sending the registration code locks the submitted password until reset",async({page})=>{
  await page.route("**/auth/v1/signup**",r=>r.fulfill({json:{id:uid,identities:[{}]}}));
  await page.goto("/register");
  await page.getByLabel("邮箱",{exact:true}).fill("signup@example.test");
  const password=page.getByLabel("密码",{exact:true});
  await password.fill("test-password");
  await page.getByRole("button",{name:"发送验证码"}).click();
  await expect(password).toBeDisabled();
  await page.getByRole("button",{name:"修改邮箱或密码"}).click();
  await expect(password).toBeEnabled();
  await expect(password).toHaveValue("");
});

const recordId = '40000000-0000-4000-8000-000000000007';
function fixtureRecord() {
  const now = new Date().toISOString();
  return {id:recordId, kind:'memo', content:'原始记录', due_at:null, completed_at:null,
    repeat_rule:null, ai_opt_in:false, created_at:now, updated_at:now};
}

test('备忘重新联网刷新失败及恢复后均保留正在编辑的草稿',async({page})=>{
  const item = fixtureRecord();
  let fail = false;
  await page.clock.install();
  await page.route('**/rest/v1/personal_items**', async route => {
    if(fail) return route.fulfill({status:400,json:{message:'test failure'}});
    return route.fulfill({json:[item]});
  });
  await page.goto('/memo/edit/'+recordId);
  const input = page.getByLabel('个人记录内容');
  await expect(input).toHaveValue(item.content);
  await input.fill('不应消失的草稿');
  fail = true;
  await page.clock.fastForward(125000);
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  const retry = page.getByRole('button',{name:'重新读取'});
  await expect(retry).toBeVisible({timeout:10000});
  await expect(input).toHaveValue('不应消失的草稿');
  fail = false;
  await retry.click();
  await expect(retry).toBeHidden();
  await expect(input).toHaveValue('不应消失的草稿');
});

test('日历从待办 RPC 完成重复项目，不直接修改个人记录',async({page})=>{
  const today = new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const item = {...fixtureRecord(),kind:'todo',content:'按时散步',due_at:today,repeat_rule:'daily',completed_at:null as string|null};
  let directWrites = 0;
  const calls:unknown[] = [];
  await page.route('**/rest/v1/rpc/life_calendar_month**',async route=>{
    expect(route.request().postDataJSON()).toEqual({p_month:today.slice(0,7)+'-01'});
    await route.fulfill({json:[{day:today,total:1,kinds:['todo']}]});
  });
  await page.route('**/rest/v1/rpc/life_calendar_day**',async route=>{
    expect(route.request().postDataJSON()).toEqual({p_day:today,p_after:null,p_limit:21});
    await route.fulfill({json:[{id:item.id,kind:'todo',title:item.content,detail:null,completed_at:item.completed_at}]});
  });
  await page.route('**/rest/v1/personal_items**',async route=>{
    if(route.request().method()!=='GET')directWrites++;
    await route.fulfill({json:[item]});
  });
  await page.route('**/rest/v1/rpc/toggle_personal_todo**',async route=>{
    calls.push(route.request().postDataJSON());
    item.completed_at = new Date().toISOString();
    await route.fulfill({json:{item,spawned:null}});
  });
  await page.goto('/settings/calendar');
  const checkbox = page.getByRole('checkbox',{name:/按时散步/});
  await checkbox.click();
  await expect.poll(()=>calls).toEqual([{p_item_id:recordId,p_done:true}]);
  await expect(checkbox).toHaveAttribute('aria-checked','true');
  expect(directWrites).toBe(0);
});

test('生活日历只加载选中日，按同日游标继续，切月清空详情', async ({page})=>{
  const today = new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const first = today.slice(0,7)+'-01';
  const other = today === first ? today.slice(0,7)+'-02' : first;
  const next = new Date(Date.parse(first+'T00:00:00Z')+32*86400000).toISOString().slice(0,7)+'-01';
  const entries = Array.from({length:22},(_,i)=>({
    id:'40000000-0000-4000-8000-'+String(i+1).padStart(12,'0'),
    kind:i===0?'memo-review':'memo',title:'当天记录 '+(i+1),
    detail:i===0?'来信建议':null,completed_at:null,
  }));
  const months:string[] = [];
  const requests:unknown[] = [];
  const direct:string[] = [];
  await page.route(/\/rest\/v1\/(personal_items|private_notes|personal_reviews)\?/,async route=>{
    direct.push(new URL(route.request().url()).pathname);
    await route.fulfill({json:[]});
  });
  await page.route('**/rest/v1/rpc/life_calendar_month**',async route=>{
    const {p_month} = route.request().postDataJSON();
    months.push(p_month);
    await route.fulfill({json:p_month===first?[{day:today,total:22,kinds:['memo-review','memo']}]:[]});
  });
  await page.route('**/rest/v1/rpc/life_calendar_day**',async route=>{
    const params = route.request().postDataJSON();
    requests.push(params);
    await route.fulfill({json:params.p_day!==today?[]:params.p_after?entries.slice(20):entries.slice(0,21)});
  });
  await page.goto('/settings/calendar');
  const button = page.getByRole('button',{name:today+'，22 项记录'});
  await button.waitFor();
  await expect(button.locator('.calendar-dots i')).toHaveCount(2);
  await expect(page.locator('.calendar-event')).toHaveCount(20);
  await expect(page.getByRole('link',{name:'打开这封回顾'})).toHaveAttribute(
    'href','/settings/reviews/memo?review='+entries[0].id,
  );
  await page.getByRole('button',{name:'加载更多记录'}).click();
  await expect(page.locator('.calendar-event')).toHaveCount(22);
  await page.getByRole('button',{name:other,exact:true}).click();
  await expect(page.locator('.calendar-empty')).toBeVisible();
  await page.getByRole('button',{name:'下个月'}).click();
  await expect(page.getByRole('button',{name:next,exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('.calendar-empty')).toBeVisible();
  expect(direct).toEqual([]);
  expect(months).toEqual([first,next]);
  expect(requests).toEqual([
    {p_day:today,p_after:null,p_limit:21},
    {p_day:today,p_after:{id:entries[19].id,kind:'memo'},p_limit:21},
    {p_day:other,p_after:null,p_limit:21},
    {p_day:next,p_after:null,p_limit:21},
  ]);
});
