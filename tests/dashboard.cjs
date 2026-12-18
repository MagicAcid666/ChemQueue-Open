// Optional offline UI smoke test. Run with node and Playwright (Chromium).
// Set CQ_TEST_CHANNEL=msedge to use a local installation of Microsoft Edge.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const read = name => fs.readFileSync(path.resolve(__dirname, '../chemqueue', name), 'utf8');
function bundle(ext) {
  const line = read('app.py').split('\n').find(s => s.includes("'/dashboard." + ext + "':"));
  const names = [...line.matchAll(/'([a-z_]+)'/g)].map(m => m[1]);
  assert.ok(names.includes(ext === 'js' ? 'app' : 'style'));
  return names.map(name => read(name + '.' + ext)).join(ext === 'js' ? '\n;\n' : '\n');
}
const js = bundle('js'), css = bundle('css'), html = read('index.html');
const prefs = {period:0, remembered:[], vaultAvailable:false, stall:60};
function configuration(types) {
  const profiles = {}, hosts = {}, modes = {}, resources = {};
  types.forEach((scheduler,i) => {
    const id = i===2 ? 'Long_Alias-For-ThirdSite' : 'Site' + i;
    hosts[id] = 'site' + i + '.example.invalid';
    modes[id] = i ? 'key' : 'off';
    profiles[id] = {id, scheduler, username:'member', host:hosts[id], port:2200+i,
      authMode:i ? 'key' : 'password', queue:'work'+i, cores:2+i, memory:4+i,
      executable:'/apps/chem'+i+'/g16'};
    if(scheduler !== 'files') resources[id] = [2+i, 4+i];
  });
  return {hosts, profiles, resources, prefs, modes};
}
async function check(browser, types) {
  const config = configuration(types);
  const context = await browser.newContext({serviceWorkers:'block'});
  const errors = [], calls = [];
  await context.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== 'https://queue.example.invalid') return route.abort();
    const send = (contentType,body) => route.fulfill({contentType:contentType+'; charset=utf-8',body});
    if(url.pathname === '/') return send('text/html',html);
    if(url.pathname === '/setup') return send('text/html','<title>Setup</title>');
    if(url.pathname === '/dashboard.js') return send('application/javascript',js);
    if(url.pathname === '/dashboard.css') return send('text/css',css);
    if(url.pathname !== '/api') return route.abort();
    const body = req.postDataJSON(), {op,user} = body;
    calls.push(body);
    const reply = data => route.fulfill({json:{data}});
    const profile = config.profiles[user];
    switch(op) {
      case 'init': return reply(config);
      case 'settings': return reply(prefs);
      case 'notices': return reply({count:0, rows:[]});
      case 'trends': return reply([]);
      case 'timingStats': return reply({resource:'default',groups:[],rows:[],excluded:[],totals:{all:0,default:0}});
      case 'usageStats': return reply({profiles:[],jobs:[],groups:[],totals:{final:0,sample:0,missing:0}});
      case 'login':
        if(body.password==='incorrect') return route.fulfill({json:{login:true,error:'Login failed'}});
        return reply(body.mode);
      case 'probe': return reply({user, scheduler:profile.scheduler, available:true, commands:{squeue:profile.scheduler==='slurm'}});
      case 'snapshot': return reply({nodes:[], jobs:profile.scheduler==='files' ? [] : [
        {user, name:user+'-job', id:'5001', state:'running', rawState:profile.scheduler==='slurm'?'RUNNING':'R',submittedAt:1,runKey:'mockRun',cores:1, workdir:'/scratch/sample'}
      ]});
      case 'browse': return reply({path:'/scratch', items:[{name:'task.sh',kind:'script',size:4,mtime:1,downloadName:'task.sh'}]});
      default: errors.push('Unexpected API request '+op); return route.abort();
    }
  });
  const page = await context.newPage();
  page.setDefaultTimeout(4000);
  page.on('pageerror',e => {errors.push(e.message); console.error(e.stack)});
  const el = s => page.locator(s);
  await page.goto('https://queue.example.invalid/#test');
  await el('#cards article').first().waitFor();
  assert.equal(await el('#cards article').count(), types.length);
  {
    for (const width of [360, 800, 1080, 1920, 1440]) {
      await page.setViewportSize({width,height:850});
      const grid = await el('#cards').evaluate(node=>({
        width:node.parentElement.clientWidth,
        columns:getComputedStyle(node).gridTemplateColumns.split(' ').length,
        scrollable:node.scrollHeight>node.clientHeight+1
      }));
      const n=types.length;
      const columns=n===1||grid.width<=980?1:grid.width>=1470&&n!==2&&n!==4?3:2;
      assert.equal(grid.columns,columns,JSON.stringify({width,n,grid}));
      if(n>4&&width===360)assert.ok(grid.scrollable);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth-window.innerWidth);
      assert.equal(overflow,0,'Dashboard overflow at '+width+'px');
    }
  }
  assert.equal(await el('#banner').isVisible(), false, await el('#banner').textContent());
  assert.ok(await el('#setupNav').isVisible());
  if(types.length===1&&types[0]==='pbs') {
    const next = context.waitForEvent('page',{timeout:4000});
    await el('#setupNav').click();
    const setup = await next;
    await setup.waitForLoadState();
    assert.equal(setup.url(),'https://queue.example.invalid/setup#test');
    assert.equal(await setup.evaluate(()=>window.opener), null);
    await setup.close();
  }
  assert.equal(await el('#upload').isVisible(), types.some(t=>t!=='files'));
  assert.equal(await el('#home .queue').isVisible(), types.some(t=>t!=='files'));
  assert.equal(calls.some(c=>c.op==='snapshot' && c.user==='Site0'), false);
  await el('button.btn[data-auth="Site0"]').click();
  assert.ok((await el('#modal').textContent()).includes('member@site0.example.invalid:2200'));
  assert.equal(await el('#method').inputValue(), 'password');
  assert.ok(await el('#keep').isHidden());
  assert.ok(await el('#probeServer').isDisabled());
  await el('#pw').fill('incorrect');
  await el('#login').click();
  await el('#modal .error').filter({hasText:'Login failed'}).waitFor();
  assert.equal(await el('#pw').inputValue(),'');
  assert.ok(await el('#probeServer').isDisabled());
  await el('#pw').fill('temporary');
  await el('#method').selectOption('key');
  assert.equal(await el('#pw').inputValue(),'');
  await el('#login').click();
  await el('#modal').waitFor({state:'hidden'});
  assert.equal(calls.findLast(c=>c.op==='login').password,'');
  await el('#options').click();
  await el('#probeAccount').selectOption('Site0');
  await el('#probeNow').click();
  await el('#testResult').filter({hasText:'SSH 正常'}).waitFor();
  await el('#modal [data-close]').first().click();
  await el('[data-tab="trends"]').click();
  await el('#charts .chartcard').first().waitFor();
  assert.equal(await el('#charts .chartcard').count(), types.length);
  assert.equal(await el('#charts .chartTools:visible').count(), types.filter(t=>t!=='files').length);
  const pbsCount = types.filter(t=>t!=='files').length;
  assert.equal(await el('#usageFromTrends').isVisible(), pbsCount>0);
  if(pbsCount) {
    await el('#usageFromTrends').click();
    await el('#usJobs').waitFor();
    assert.equal(await el('#usUser option').count(), pbsCount+1);
    await el('#usTiming').click();
    await el('#timingCards').waitFor();
    assert.equal(await el('.timing-server').count(), pbsCount);
    await el('#modal [data-close]').first().click();
  }
  await el('[data-tab="home"]').click();
  if(types[0]==='slurm') {
    if(types.filter(t=>t!=='files').length>1)await el('[data-scope="Site0"]').click();
    assert.ok(await el('#upload').isEnabled());
    assert.equal(await el('.jobname').textContent(),'sample');
    await el('#search').fill('Site0-job');
    await el('.jobname').click();
    assert.equal(await el('#modal h2').first().textContent(),'sample');
    assert.ok((await el('#modal').textContent()).includes('Site0-job'));
    assert.equal(await el('#modal [data-op=delete]').count(), 1);
    assert.ok((await el('#modal').textContent()).includes('Slurm'));
    await el('[data-op=delete]').click();
    await el('#checkId').waitFor();
    assert.ok(await el('#execute').isDisabled());
    assert.ok((await el('#checkId').locator('xpath=ancestor::dialog').textContent()).includes('scancel'));
    await page.keyboard.press('Escape');
    await el('#modal [data-close]').first().click();
    await el('#estimateSlots').click();
    assert.equal(await el('[data-fit]').count(), types.filter(t=>t!=='files').length);
    await el('#modal [data-close]').first().click();
  }
  if(types.includes('files')) {
    await el('[data-files]').first().click();
    await el('.file-row').waitFor();
    assert.ok(await el('#files [data-do="new"]').isHidden());
    assert.ok(await el('#fileUpload').isEnabled());
    assert.ok(await el('.file-row [data-download]').isVisible());
    assert.ok(await el('.file-row .fname').isDisabled());
    await el('[data-tab="home"]').click();
  }
  if(types.some(t=>t!=='files')) {
    await el('[data-scope=""]').click();
    await el('#upload').click();
    await el('#bUser').waitFor();
    assert.equal(await el('#bUser option').count(), types.filter(t=>t!=='files').length);
    for (const p of Object.values(config.profiles).filter(p=>p.scheduler!=='files')) {
      await el('#bUser').selectOption(p.id);
      assert.equal(await el('#bQueue').inputValue(),p.queue);
      assert.equal(await el('#bExe').inputValue(),p.executable);
      assert.equal(await el('#bCores').inputValue(),String(p.cores));
      assert.equal(await el('#bMem').inputValue(),String(p.memory));
    }
  }
  assert.deepEqual(errors,[]);
  await context.close();
  console.log('PASS', types.join(' / '));
}
(async () => {
  const browser = await chromium.launch({channel:process.env.CQ_TEST_CHANNEL});
  try {
    for(const types of [['files'],['slurm'],['pbs'],['slurm','files','pbs'],['pbs','pbs','pbs'],['slurm','pbs'],['slurm','files','pbs','slurm','pbs','slurm'],Array(32).fill('slurm')])
      await check(browser,types);
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode=1});
