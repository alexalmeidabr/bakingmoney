/* No npm dependencies: use Chromium's CDP on loopback with an isolated profile.
   A fresh synthetic certificate is trusted only by its SPKI, only in this test.
   No production data, profile, port, firewall or server is touched. */
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const readline = require('node:readline');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function eventually(fn, label) {
  for (let i=0;i<100;i++) { const result=await fn(); if(result)return result; await pause(100); }
  throw new Error('Timed out: '+label);
}
async function main() {
  const pinMode = process.argv.includes('--pin');
  const python = process.env.BAKINGMONEY_TEST_PYTHON || 'python';
  const chrome = process.env.BAKINGMONEY_TEST_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const tempRoot = fs.realpathSync(os.tmpdir());
  const profile = fs.mkdtempSync(path.join(tempRoot, 'bakingmoney-mobile-browser-'));
  const fixture = spawn(python, ['tools/mobile_test_fixture.py', ...(pinMode ? ['--pin'] : [])], {windowsHide:true, stdio:['pipe','pipe','pipe']});
  let browser, ws, diagnostics;
  try {
    const lines = readline.createInterface({input:fixture.stdout});
    let descriptor, errors='';
    fixture.stderr.on('data', data=>errors+=data);
    lines.on('line', line=>{try {const parsed=JSON.parse(line);if(parsed.spki)descriptor=parsed;}catch{}});
    const {port,spki} = await eventually(()=>descriptor,'fixture: '+errors);
    browser = spawn(chrome, ['--headless=new','--remote-debugging-port=0','--remote-debugging-address=127.0.0.1',
      '--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking',
      '--disable-component-update','--disable-sync','--disable-extensions','--ignore-certificate-errors-spki-list='+spki,
      'about:blank'], {windowsHide:true, stdio:['ignore','ignore','pipe']});
    let browserErrors='';
    browser.stderr.on('data',data=>browserErrors+=data);
    const active = path.join(profile,'DevToolsActivePort');
    const debugPort = await eventually(()=>{
      if(browser.exitCode!==null)throw new Error('Headless browser exited '+browser.exitCode+': '+browserErrors);
      return fs.existsSync(active)&&fs.readFileSync(active,'utf8').split('\n')[0];
    },'headless browser');
    const pages = await (await fetch('http://127.0.0.1:'+debugPort+'/json/list')).json();
    ws = new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
    await once(ws,'open');
    const pending = new Map(), exceptions=[], responses=[]; let seq=0;
    ws.addEventListener('message',event=>{
      const message=JSON.parse(event.data);
      if(message.id) {const callbacks=pending.get(message.id);pending.delete(message.id);message.error?callbacks.reject(message.error):callbacks.resolve(message.result);}
      if(message.method==='Runtime.exceptionThrown')exceptions.push(message.params.exceptionDetails.exception?.description||message.params.exceptionDetails.text);
      if(message.method==='Network.responseReceived')responses.push([message.params.response.url,message.params.response.status]);
      if(message.method==='Network.requestWillBeSentExtraInfo') {
        const headers=message.params.headers;
        responses.push({origin:headers.Origin,site:headers['Sec-Fetch-Site'],host:headers.Host,type:headers['Content-Type']});
      }
    });
    const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
    const evaluate=async expression=>{
      const value=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
      if(value.exceptionDetails)throw new Error(value.exceptionDetails.text+': '+value.exceptionDetails.exception?.description);
      return value.result.value;
    };
    await send('Runtime.enable');
    await send('Network.enable');
    await send('Page.enable');
    diagnostics=async()=>({page:await evaluate("({url:location.href,text:document.body?.innerText?.slice(0,2000)})"),exceptions,responses,errors});
    await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:5});
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await send('Page.navigate',{url:'https://127.0.0.1:'+port+'/'});
    await eventually(()=>evaluate("Boolean(document.querySelector('input[name=password]'))"),'login');
    if (pinMode) {
      const field = await evaluate(`(()=>{const input=document.querySelector('input[name=password]');
        input.value='abcd';const rejectsLetters=!input.checkValidity();
        input.value='0427';return {rejectsLetters, acceptsPin:input.checkValidity(),
          inputMode:input.inputMode,min:input.minLength,max:input.maxLength}})()`);
      assert.deepEqual(field,{rejectsLetters:true,acceptsPin:true,inputMode:'numeric',min:4,max:4});
    }
    const credential = pinMode ? '0427' : 'synthetic-password-never-deployed';
    await evaluate("document.querySelector('input[name=password]').value="+JSON.stringify(credential)+"; document.querySelector('form').requestSubmit()");
    await eventually(()=>evaluate("Boolean(document.querySelector('.mobile-access-banner'))"),'mobile dashboard');
    await eventually(()=>evaluate("document.querySelector('#analysis-status')?.textContent.includes('Loaded') || document.querySelector('#analysis-table tbody')?.children.length>0"),'analysis');
    for (const width of [390, 844, 1440]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:width<900});
      const result=await evaluate(`({width:innerWidth,body:document.documentElement.scrollWidth,menus:[...document.querySelectorAll('.menu-item')].filter(n=>n.getBoundingClientRect().width>0).map(n=>n.dataset.view),addHidden:document.querySelector('#analysis-add-btn').getBoundingClientRect().width===0})`);
      assert.deepEqual(result.menus,['analysis','positions','news-monitor']);
      assert(result.addHidden);
      assert(result.body<=result.width+1,JSON.stringify(result));
    }
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await evaluate("document.querySelector('#analysis-table tbody button, #analysis-table tbody a')?.click()");
    // Use the real dashboard navigation, regardless of the row renderer's tag.
    await evaluate("navigateToScreen({view:'analysis',detail:{kind:'analysis',symbol:'NVDA'}})");
    await eventually(()=>evaluate("document.querySelector('#analysis-detail-status')?.textContent.includes('Loaded')"),'company detail');
    await evaluate("const d=document.querySelector('#work-review-details'); d.open=true");
    await eventually(()=>evaluate("document.querySelectorAll('.wr-node').length>0"),'workflow');
    const graph = await evaluate("({overflow:document.documentElement.scrollWidth<=innerWidth+1, touch:getComputedStyle(document.querySelector('.wr-viewport')).touchAction, info:getComputedStyle(document.querySelector('.wr-info')).minHeight, count:document.querySelectorAll('.wr-node').length})");
    assert(graph.overflow,JSON.stringify(graph));
    assert(graph.touch==='manipulation'||graph.touch.includes('pan-x')&&graph.touch.includes('pan-y'),JSON.stringify(graph));
    assert.equal(graph.info,'44px');
    assert.equal(await evaluate("Boolean(document.querySelector('#analysis-frontier-score-select'))"),false);
    await evaluate("document.querySelector('.wr-viewport').scrollIntoView({block:'center'})");
    const scrollPoint=await evaluate("(()=>{const r=document.querySelector('.wr-viewport').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+Math.min(140,r.height/2)}})()");
    await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[scrollPoint]});
    for(let distance=20;distance<=120;distance+=20) {
      await send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:scrollPoint.x,y:scrollPoint.y-distance}]});
      await pause(40);
    }
    await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await eventually(()=>evaluate("document.querySelector('.wr-viewport').scrollTop>0"),'Native touch graph scrolling');
    await evaluate("document.querySelector('.wr-info').click()");
    assert(await evaluate("Boolean(document.querySelector('.wr-dialog[open]'))"));
    await evaluate("document.querySelector('.wr-dialog').close(); document.querySelector('[data-view=positions]').click()");
    await eventually(()=>evaluate("document.querySelector('#positions').classList.contains('active') && document.querySelector('#positions-table tbody')?.textContent.includes('NVDA')"),'saved portfolio rows');
    assert(await evaluate("document.documentElement.scrollWidth<=innerWidth+1"),'Portfolio overflow');
    await evaluate("document.querySelector('[data-view=news-monitor]').click()");
    await eventually(()=>evaluate("Boolean(document.querySelector('.monitor-dashboard'))"),'news monitor');
    assert(await evaluate("document.documentElement.scrollWidth<=innerWidth+1"),'News Monitor overflow');
    await evaluate("navigateToScreen({view:'news-monitor',detail:{kind:'news-story',symbol:'NVDA',storyId:'synthetic.disclosure.v2'}})");
    await eventually(()=>evaluate("document.querySelector('#news-monitor-content')?.innerText.includes('Dotted identifier mobile review fixture')"),'dotted News story details');
    assert.equal(await evaluate("localStorage.getItem(POSITIONS_CACHE_KEY)"),null);
    assert.deepEqual(exceptions,[]);
    console.log(JSON.stringify({passed:true,credential:pinMode?'pin':'password',viewports:[390,844,1440],graph,exceptions}));
  } catch(error) {
    if(diagnostics)console.error(JSON.stringify(await diagnostics()));
    throw error;
  } finally {
    if(ws)ws.close();
    if(browser)browser.kill();
    fixture.stdin.end();
    await Promise.race([once(fixture,'exit'),pause(5000)]);
    if(fixture.exitCode===null)fixture.kill();
    // Chrome may still be releasing profile files. Only this verified temp
    // profile is eligible for cleanup; never delete a user's browser profile.
    const cleanupTarget=fs.realpathSync(profile);
    assert.equal(path.dirname(cleanupTarget).toLowerCase(),tempRoot.toLowerCase());
    assert(path.basename(cleanupTarget).startsWith('bakingmoney-mobile-browser-'));
    for(let i=0;i<10;i++){try{fs.rmSync(cleanupTarget,{recursive:true,force:true});break;}catch{await pause(100);}}
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});

