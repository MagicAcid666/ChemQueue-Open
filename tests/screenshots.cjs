// Render only a fresh synthetic demo. No existing URL, profile or account is accepted.
const {spawn} = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const {chromium} = require('playwright');
const code = String.raw`
import sys, threading, tempfile, os
sys.path.insert(0, sys.argv[1])
with tempfile.TemporaryDirectory() as folder:
    os.environ['CHEMQUEUE_OPEN_DATA_PARENT'] = folder
    import app
    app.profiles.activate(True)
    panel = app.Dashboard(True)
    with app.make_server(panel) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print('http://'+server.address+'/#'+panel.key, flush=True)
        input()
        server.shutdown()
        panel.close()
`;

(async () => {
  const output = path.resolve(__dirname, '../docs/screenshots');
  fs.mkdirSync(output, {recursive:true});
  const child = spawn(process.env.CQ_TEST_PYTHON || 'python',
    ['-B','-X','utf8','-u','-c',code,path.resolve(__dirname,'../chemqueue')], {windowsHide:true});
  child.stderr.pipe(process.stderr);
  let browser;
  try {
    const url = await new Promise((ok,fail) => {
      child.stdout.once('data', b => ok(new URL(String(b).trim())));
      child.once('error',fail);
      child.once('exit',() => fail(Error('Demo unavailable')));
    });
    if (url.hostname !== '127.0.0.1') throw Error('Expected loopback');
    browser = await chromium.launch({channel:process.env.CQ_TEST_CHANNEL || undefined});
    const page = await browser.newPage({viewport:{width:1440,height:900},locale:'zh-CN'});
    page.setDefaultTimeout(12000);
    await page.route('**/*', r => new URL(r.request().url()).origin === url.origin ? r.continue() : r.abort());
    await page.goto(url.href);
    await page.waitForSelector('#body [data-job]');
    for (const alias of ['Alpha','Beta']) await page.locator('#cards').getByText(alias, {exact:true}).first().waitFor();
    const shot = async name => {
      await page.mouse.move(0,0);
      await page.evaluate(() => document.fonts.ready);
      await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
    };
    await shot('dashboard');
    await page.click('[data-tab=archive]');
    await page.waitForSelector('#archiveTable tbody tr');
    await shot('projects');
  } finally {
    if (browser) await browser.close();
    child.stdin.end('\n');
  }
})().catch(e => {console.error(e.message.replace(/https?:\/\/\S+/g,'[local]'));process.exitCode=1;});
