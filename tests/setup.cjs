/* End-to-end first run using the real loopback HTTP server and temporary storage. */
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {chromium}=require('playwright');
const path=require('node:path');
const server=String.raw`
import os,sys,tempfile,threading
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
with tempfile.TemporaryDirectory() as tmp:
 os.environ['CHEMQUEUE_OPEN_DATA_PARENT']=tmp
 import app, profiles, engine
 profiles.activate()
 assert not profiles.HOSTS
 with patch.object(engine,'native',None),patch.object(app.Account,'call',side_effect=AssertionError) as remote:
  panel=app.Dashboard()
  panel.services.start()
  panel.browser=app.BrowserWatch()
  with app.make_server(panel) as s:
   threading.Thread(target=s.serve_forever,daemon=True).start()
   print('http://'+s.address+'/#'+panel.key,flush=True)
   input()
   s.shutdown()
   panel.close()
   panel.services.ledger.db.close()
  remote.assert_not_called()
  assert set(panel.services.ranges.epoch)==set(panel.accounts)
  assert set(panel.services.dispatcher.admission)==set(panel.accounts)
  assert len(profiles.read()[0]['profiles'])==3
  assert not any('password' in p for p in profiles.PROFILES.values())
`;
(async()=>{
 const c=spawn(process.env.CQ_TEST_PYTHON||'python',['-B','-X','utf8','-u','-c',server,path.join(__dirname,'../chemqueue')],{windowsHide:true});
 c.stderr.pipe(process.stderr);
 const exited=new Promise(r=>c.once('exit',r));
 let browser;
 try{
  const url=await Promise.race([new Promise(r=>c.stdout.once('data',b=>r(String(b).trim()))),exited.then(()=>{throw Error('server startup failed')})]);
  browser=await chromium.launch({channel:process.env.CQ_TEST_CHANNEL});
  const p=await browser.newPage();
  p.setDefaultTimeout(6000);
  const errors=[];p.on('pageerror',e=>errors.push(e.message));
  await p.goto(url);await p.waitForSelector('#profile');
  for(const id of ['pbs','slurm','files']){
   await p.click('#add');
   await p.fill('[name=id]',id);
   await p.fill('[name=host]',id+'.example.org');
   await p.fill('[name=username]','member');
   await p.selectOption('[name=scheduler]',id);
   if(id==='pbs'){
    await p.selectOption('[name=authMode]','keyBuiltin');
    assert.ok(await p.isVisible('[name=keyFile]'));
   }
   assert.equal(await p.isChecked('[name=legacyHostRSA]'),false);
   if(id==='slurm'){
    await p.selectOption('[name=authMode]','password');
    await p.check('[name=legacyHostRSA]');
   }
   await p.click('#save');
   await p.waitForSelector('[data-site='+id+']');
  }
  // Selection and connection details are saved separately. Neither save should
  // silently replace a draft in the other pane.
  await p.click('[data-site=pbs]');
  await p.fill('[name=cores]','7');
  await p.uncheck('#sites input[value=files]');
  await p.click('#applySites');
  await p.waitForFunction(()=>document.querySelector('#applySites').disabled && !document.querySelector('#enter').disabled);
  assert.equal(await p.inputValue('[name=id]'),'pbs');
  assert.equal(await p.inputValue('[name=cores]'),'7');
  await p.uncheck('#sites input[value=slurm]');
  await p.click('#save');
  await p.waitForFunction(()=>document.querySelector('#message').textContent.includes('连接已保存'));
  assert.equal(await p.locator('#sites input:checked').count(),1);
  assert.ok(await p.isDisabled('#enter'));
  assert.ok(await p.isEnabled('#applySites'));
  await p.click('#applySites');
  await p.waitForFunction(()=>document.querySelector('#applySites').disabled && !document.querySelector('#enter').disabled);
  await p.reload();await p.waitForSelector('[data-site=slurm]');
  assert.equal(await p.locator('#sites input:checked').count(),1);
  await p.click('[data-site=slurm]');
  assert.equal(await p.isChecked('[name=legacyHostRSA]'),true);
  await p.click('[data-site=pbs]');
  assert.equal(await p.inputValue('[name=cores]'),'7');
  assert.equal(await p.isChecked('[name=legacyHostRSA]'),false);
  for(const selector of ['files','slurm'])await p.check('#sites input[value='+selector+']');
  await p.click('#applySites');
  await p.waitForFunction(()=>document.querySelector('#applySites').disabled && !document.querySelector('#enter').disabled);
  await p.click('#enter');await p.waitForSelector('[data-auth=slurm]');
  assert.equal(await p.locator('.cardtop [data-auth]').count(),3);
  await p.click('[data-auth=pbs]');
  assert.equal(await p.inputValue('#method'),'keyBuiltin');
  assert.ok(!await p.isVisible('#pw'));
  assert.ok(await p.isVisible('#sshTip'));
  await p.keyboard.press('Escape');
  await p.click('[data-auth=slurm]');
  assert.equal(await p.inputValue('#method'),'password');
  assert.equal(await p.inputValue('#pw'),'');
  await p.keyboard.press('Escape');
  await p.reload();await p.waitForSelector('[data-auth=files]');
  assert.deepEqual(errors,[]);
  console.log('PASS setup → dashboard → login dialog → reload');
 }finally{
  if(browser)await browser.close();
  c.stdin.end('\n');
  assert.equal(await exited,0);
 }
})().catch(e=>{console.error(e);process.exitCode=1});

