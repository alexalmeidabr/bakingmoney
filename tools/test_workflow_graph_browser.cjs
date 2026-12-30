/* Isolated Chromium layout regression. Run with Node 22+ and Chrome installed:
   node tools/test_workflow_graph_browser.cjs
   Optional BAKINGMONEY_TEST_CHROME selects another Chromium executable.
   Uses only synthetic in-memory records, a loopback server and a fresh profile. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const http=require('node:http');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const root=path.resolve(__dirname,'..');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function eventually(fn,label){
 for(let i=0;i<100;i++){const value=await fn();if(value)return value;await pause(50);}
 throw new Error('Timed out: '+label);
}
const nodes=[
 {id:'admin',label:'Prepare inputs',kind:'coordinator'},
 ...Array.from({length:5},(_,i)=>({id:'a'+i,label:'Evidence author '+i,kind:'agent',parents:['admin']})),
 {id:'coord',label:'Check preparation',kind:'coordinator',parents:['admin']},
 {id:'lead',label:'Analytical Lead',kind:'coordinator',origin:'stage',stage:'lead',parents:['a0','a1','a2','a3','a4','coord']},
 {id:'scenario',label:'Scenario',kind:'agent',parents:['lead']},
 {id:'final',label:'Final validation',kind:'system',parents:['scenario']}
];
const edges=nodes.flatMap(n=>(n.parents||[]).map(source=>({source,target:n.id,kind:source==='a0'?'handoff':'dependency',artifacts:[]})));
const fixture=`<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="/static/styles.css"><link rel="stylesheet" href="/static/mobile.css">
<button onclick="document.getElementById('work').style.display='';document.getElementById('news').style.display='none'">Work graph</button>
<button onclick="document.getElementById('work').style.display='none';document.getElementById('news').style.display=''">News graph</button>
<div style="max-width:1200px;margin:auto"><div id="work"></div><div id="news" style="display:none"></div></div>
<div id="analysis-news-panel" hidden></div><button id="analysis-detail-news-tab" hidden></button>
<script src="/static/work_review_graph.js"></script><script src="/static/company_news.js"></script>
<script>
const nodes=${JSON.stringify(nodes)},edges=${JSON.stringify(edges)};
const coordinator={label:'Waiting',reason:'Synthetic recorded status',task_count:2,historical_task_count:0};
const record={id:'synthetic',symbol:'TEST',base_version_id:1,status:'running',stages:{save:{}},
 workflow:{coordinator,nodes:nodes.map(n=>({...n,status:'completed',artifacts:[]})),edges}};
const story={id:'synthetic',title:'Synthetic disclosure',status:'no_change',development:'developing',revision:1,sources:[],
 review_execution:{coordinator},agents:nodes.map(n=>({...n,stage:n.stage||'evidence',state:'completed',artifacts:[],
 inputs:(n.parents||[]).map(agent_id=>({agent_id,artifact_names:agent_id==='a0'?['brief.md']:[]}))}))};
window.fetch=async()=>new Response(JSON.stringify({story,history:[]}));
window.renderer=WorkReviewGraph.create(window,document.getElementById('work'),()=>{});
renderer.render(record,{mode:'company',runs:[record]});
CompanyNews.openMonitorStory(document.getElementById('news'),'TEST','synthetic',()=>{},()=>{}).then(()=>{
 document.querySelector('.news-execution-log').open=true;window.ready=true;
});
</script>`;

async function main(){
 const server=http.createServer((req,res)=>{
  if(req.url==='/'){res.setHeader('Content-Type','text/html');res.end(fixture);return;}
  if(['/static/styles.css','/static/mobile.css','/static/work_review_graph.js','/static/company_news.js'].includes(req.url)){
   res.setHeader('Content-Type',req.url.endsWith('.css')?'text/css':'text/javascript');res.end(fs.readFileSync(path.join(root,req.url)));return;
  }
  res.writeHead(404);res.end();
 });
 server.listen(0,'127.0.0.1');await once(server,'listening');
 if(process.argv.includes('--serve')){
  console.log('http://127.0.0.1:'+server.address().port+'/');
  await new Promise(resolve=>process.once('SIGINT',resolve));server.close();server.closeAllConnections();return;
 }
 const temp=fs.realpathSync(os.tmpdir()),profile=fs.mkdtempSync(path.join(temp,'bakingmoney-graph-'));
 let chrome,ws;
 try{
  chrome=spawn(process.env.BAKINGMONEY_TEST_CHROME||'C:/Program Files/Google/Chrome/Application/chrome.exe',[
   '--headless=new','--remote-debugging-port=0','--remote-debugging-address=127.0.0.1','--user-data-dir='+profile,
   '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-extensions',
   '--disable-crash-reporter','--disable-breakpad','about:blank'
  ],{windowsHide:true,stdio:['ignore','ignore','pipe']});
  let errors='';chrome.stderr.on('data',data=>errors+=data);chrome.on('error',error=>errors+=error.message);
  const active=path.join(profile,'DevToolsActivePort');
  const port=await eventually(()=>{if(chrome.exitCode!==null)throw new Error(errors);return fs.existsSync(active)&&fs.readFileSync(active,'utf8').split('\n')[0];},'Chromium '+errors);
  const pages=await(await fetch('http://127.0.0.1:'+port+'/json/list')).json();
  ws=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await once(ws,'open');
  let seq=0;const pending=new Map(),exceptions=[];
  ws.addEventListener('message',event=>{
   const message=JSON.parse(event.data);
   if(message.id){const p=pending.get(message.id);pending.delete(message.id);message.error?p.reject(message.error):p.resolve(message.result);}
   if(message.method==='Runtime.exceptionThrown')exceptions.push(message.params.exceptionDetails.text);
  });
  const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
  const evaluate=async expression=>{
   const value=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
   if(value.exceptionDetails)throw new Error(value.exceptionDetails.exception?.description||value.exceptionDetails.text);
   return value.result.value;
  };
  await send('Runtime.enable');await send('Page.enable');
  await send('Page.navigate',{url:'http://127.0.0.1:'+server.address().port+'/'});
  await eventually(()=>evaluate('Boolean(window.ready)'),'graphs ready');
  await send('Emulation.setDeviceMetricsOverride',{width:1200,height:900,deviceScaleFactor:1,mobile:false});
  await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
  const defaultSize=await evaluate(`(()=>{
   const host=document.getElementById('work'),g=host.querySelector('.wr-graph'),v=host.querySelector('.wr-viewport'),card=g.querySelector('.wr-node');
   return {scale:new DOMMatrix(getComputedStyle(g).transform).a,horizontalScroll:v.scrollWidth>v.clientWidth,
    shownWidth:card.getBoundingClientRect().width,naturalWidth:parseFloat(getComputedStyle(card).width)};
  })()`);
  assert.equal(defaultSize.scale,1,'New reviews open at Actual size');
  assert(defaultSize.horizontalScroll,'Wide reviews retain horizontal scrolling');
  assert(Math.abs(defaultSize.shownWidth-defaultSize.naturalWidth)<1,'Cards render at their natural readable size');
  const zoomState=await evaluate(`(()=>{
   const scale=()=>new DOMMatrix(getComputedStyle(document.querySelector('#work .wr-graph')).transform).a;
   [...document.querySelectorAll('#work button')].find(n=>n.textContent==='Fit graph').click();
   const fitted=scale();renderer.render({...record,revision:2},{mode:'company',runs:[record]});
   const refreshed=scale();renderer.render({...record,id:'different-review'},{mode:'company'});
   const newReview=scale();renderer.clear();renderer.render(record,{mode:'company',runs:[record]});
   return {fitted,refreshed,newReview,reopened:scale()};
  })()`);
  assert(zoomState.fitted<1,'Fit graph remains available explicitly');
  assert(Math.abs(zoomState.refreshed-zoomState.fitted)<.001,'Polling preserves an explicitly chosen fit');
  assert.equal(zoomState.newReview,1,'Another review defaults to Actual size');
  assert.equal(zoomState.reopened,1,'Reopening a review defaults to Actual size');
  const results=[];
  for(const width of [1440,390,1023,1024,844,390]){
   await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<1024});
   await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
   for(const id of ['work','news']){
    await evaluate(`document.getElementById('work').style.display='${id==='work'?'':'none'}';document.getElementById('news').style.display='${id==='news'?'':'none'}'`);
    // Restore natural scale after prior explicit fit/zoom checks.
    if(id==='work')await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Actual size').click()`);
    const check=async()=>evaluate(`(()=>{
     const host=document.getElementById('${id}'),graph=host.querySelector('${id==='work'?'.wr-graph':'.news-graph'}');
     const cards=[...graph.querySelectorAll('.wr-node')],box=label=>cards.find(n=>n.querySelector('strong').textContent===label)?.getBoundingClientRect();
     const a=box('Prepare inputs'),b=box('Evidence author 0'),c=box('Analytical Lead');
     const horizontal=innerWidth>=1024;
     const direction=horizontal?b.left>a.right&&c.left>b.right:b.top>a.bottom&&c.top>b.bottom;
     const parallel=cards.filter(n=>n.querySelector('strong').textContent.startsWith('Evidence author'));
     const siblings=horizontal?parallel.every(n=>Math.abs(n.getBoundingClientRect().left-b.left)<1):true;
     const paths=[...graph.querySelectorAll('path[marker-end]')];
     const geometry=paths.every(p=>{
      const v=p.getAttribute('d').match(/-?[\\d.]+/g).map(Number),r=graph.getBoundingClientRect();
      return cards.some(n=>{const a=n.getBoundingClientRect();return Math.abs(v[0]+r.left-(horizontal?a.right:a.left+a.width/2))<1&&Math.abs(v[1]+r.top-(horizontal?a.top+a.height/2:a.bottom))<1;})&&
       cards.some(n=>{const b=n.getBoundingClientRect();return Math.abs(v.at(-2)+r.left-(horizontal?b.left-3:b.left+b.width/2))<1&&Math.abs(v.at(-1)+r.top-(horizontal?b.top+b.height/2:b.top-3))<1;});
     });
     return {direction,siblings,geometry,edges:paths.length,overflow:document.documentElement.scrollWidth<=innerWidth+1};
    })()`);
    // Hidden graphs redraw asynchronously; every() also accepts an empty arrow set.
    const value=await eventually(async()=>{const v=await check();return v.edges===edges.length&&v.direction&&v.geometry&&v;},id+' layout at '+width);
    assert(value.siblings,JSON.stringify(value));assert.equal(value.edges,edges.length);assert(value.overflow,JSON.stringify(value));
    if(id==='work'){
     for(const action of ['Fit graph','Zoom in']){
      await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='${action}').click()`);
      await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
      const scaled=await evaluate(`(()=>{
       const host=document.getElementById('work'),g=host.querySelector('.wr-graph'),v=host.querySelector('.wr-viewport');
       const cards=[...g.querySelectorAll('.wr-node')],horizontal=innerWidth>=1024;
       const scale=new DOMMatrix(getComputedStyle(g).transform).a;
       const near=(a,b)=>Math.abs(a-b)<1;
       const geometry=[...g.querySelectorAll('path[marker-end]')].every(p=>{
        const start=p.getPointAtLength(0).matrixTransform(p.getScreenCTM());
        const end=p.getPointAtLength(p.getTotalLength()).matrixTransform(p.getScreenCTM());
        return cards.some(n=>{const r=n.getBoundingClientRect();return near(start.x,horizontal?r.right:r.left+r.width/2)&&near(start.y,horizontal?r.top+r.height/2:r.bottom);})&&
         cards.some(n=>{const r=n.getBoundingClientRect();return near(end.x,horizontal?r.left-3*scale:r.left+r.width/2)&&near(end.y,horizontal?r.top+r.height/2:r.top-3*scale);});
       });
       return {geometry,fit:innerWidth<1024||v.scrollWidth<=v.clientWidth+1&&v.scrollHeight<=v.clientHeight+1,
        green:cards.filter(n=>n.dataset.state==='completed').every(n=>getComputedStyle(n).backgroundColor==='rgb(237, 248, 241)')};
      })()`);
      assert(scaled.geometry&&scaled.green&&(action!=='Fit graph'||scaled.fit),JSON.stringify({width,action,...scaled}));
     }
     await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Actual size').click()`);
    }
    // Coordinator collapse, visibility projection and expanded mode keep working.
    for(const text of ['Collapse coordinator tasks','Expand coordinator tasks','Hide coordinator & system steps','Show coordinator & system steps','Expand graph','Exit expanded view']){
     await evaluate(`[...document.getElementById('${id}').querySelectorAll('button')].find(n=>n.textContent==='${text}').click()`);
     await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
    }
    const refreshed=await check();assert(refreshed.direction&&refreshed.geometry,JSON.stringify(refreshed));
    await evaluate(`document.getElementById('${id}').querySelector('.wr-info').click()`);
    assert(await evaluate('Boolean(document.querySelector("dialog[open]"))'));
    await evaluate('document.querySelector("dialog[open]").close()');
    results.push({width,graph:id,...value});
   }
  }
  // Real pointer input still pans desktop columns; graph redraw keeps its offset.
  await send('Emulation.setDeviceMetricsOverride',{width:1200,height:900,deviceScaleFactor:1,mobile:false});
  await evaluate("document.getElementById('work').style.display='';document.getElementById('news').style.display='none'");
  await evaluate("[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Actual size').click()");
  await evaluate("document.querySelector('#work .wr-viewport').scrollIntoView({block:'center'})");
  const point=await evaluate("(()=>{const v=document.querySelector('#work .wr-viewport');v.scrollLeft=0;const r=v.getBoundingClientRect();return {x:r.left+Math.min(400,r.width/2),y:r.top+80}})()");
  await send('Input.dispatchMouseEvent',{type:'mousePressed',...point,button:'left',clickCount:1});
  await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:point.x-100,y:point.y,button:'left',buttons:1});
  await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x-100,y:point.y,button:'left',clickCount:1});
  assert(await evaluate("document.querySelector('#work .wr-viewport').scrollLeft>0"),'Desktop drag pans horizontally');
  for(const id of ['work','news']){
   await evaluate(`document.getElementById('work').style.display='${id==='work'?'':'none'}';document.getElementById('news').style.display='${id==='news'?'':'none'}'`);
   if(id==='work')await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Fit graph').click()`);
   const point=await evaluate(`(()=>{const card=document.querySelector('#${id} [data-workflow-card="a0"]');card.scrollIntoView({block:'center',inline:'center'});const r=card.getBoundingClientRect();return {x:r.left+r.width/2,y:r.bottom-15};})()`);
   await send('Input.dispatchMouseEvent',{type:'mousePressed',...point,button:'left',clickCount:1});
   await send('Input.dispatchMouseEvent',{type:'mouseReleased',...point,button:'left',clickCount:1});
   const selection=()=>evaluate(`(()=>{const h=document.getElementById('${id}'),paths=[...h.querySelectorAll('.wr-connected')];return {selected:h.querySelector('.wr-selected')?.dataset.workflowCard,count:paths.length,blue:paths.every(p=>getComputedStyle(p).stroke==='rgb(29, 78, 216)'&&getComputedStyle(p).strokeWidth==='4px')};})()`);
   assert.deepEqual(await selection(),{selected:'a0',count:2,blue:true},id+' real card click selects connected incoming and outgoing arrows');
   // Dragging a selected card must pan without toggling its selection.
   await send('Input.dispatchMouseEvent',{type:'mousePressed',...point,button:'left',clickCount:1});
   await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:point.x-35,y:point.y,button:'left',buttons:1});
   await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x-35,y:point.y,button:'left',clickCount:1});
   assert.equal((await selection()).selected,'a0');
   await evaluate(`document.querySelector('#${id} [data-workflow-card="a0"] .wr-info').click()`);
   assert.equal((await selection()).selected,'a0');
   await evaluate('document.querySelector("dialog[open]").close()');
   if(id==='work'){
    await evaluate("renderer.render({...record,revision:2},{mode:'company',runs:[record]})");
    assert.deepEqual(await selection(),{selected:'a0',count:2,blue:true},'selection survives progress refresh');
   }
   await evaluate(`document.querySelector('#${id} [data-workflow-card="a0"]').focus()`);
   await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Enter',code:'Enter',windowsVirtualKeyCode:13});
   await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Enter',code:'Enter',windowsVirtualKeyCode:13});
   assert.equal((await selection()).count,0,'keyboard toggles selection');
  }
  await evaluate("document.getElementById('work').style.display='';document.getElementById('news').style.display='none'");
  // Fit includes coordinator and every analytical card. Runtime is unscaled and
  // belongs to the graph header, so neither axis of panning can move it.
  const timing=await evaluate(`(()=>{
   const host=document.getElementById('work'),v=host.querySelector('.wr-viewport'),clock=host.querySelector('.wr-runtime');
   const before=clock.getBoundingClientRect();v.scrollLeft=150;v.scrollTop=150;
   const after=clock.getBoundingClientRect();
   [...host.querySelectorAll('button')].find(n=>n.textContent==='Fit graph').click();
   return {fixed:before.left===after.left&&before.top===after.top,
    fits:v.scrollWidth<=v.clientWidth+1&&v.scrollHeight<=v.clientHeight+1,
    size:{width:v.clientWidth,height:v.clientHeight,scrollWidth:v.scrollWidth,scrollHeight:v.scrollHeight,
     graphWidth:host.querySelector('.wr-graph').getBoundingClientRect().width,graphHeight:host.querySelector('.wr-graph').getBoundingClientRect().height,
     transform:host.querySelector('.wr-graph').style.transform},
    coordinator:!!v.querySelector('.wr-coordinator-task')&&!host.querySelector('.wr-coordinator-details').open,
    duplicate:!!host.querySelector('.wr-outcome')};
  })()`);
  assert(timing.fixed&&timing.fits&&timing.coordinator&&!timing.duplicate,JSON.stringify(timing));
  await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Actual size').click()`);
  const keyboardScroll=await evaluate(`(()=>{
   const v=document.querySelector('#work .wr-viewport'),c=document.querySelector('#work [data-workflow-card="final"]');
   v.scrollLeft=0;v.scrollTop=0;c.focus();
   const r=c.getBoundingClientRect(),b=v.getBoundingClientRect();
   return {visible:r.left>=b.left&&r.right<=b.right,viewportScroll:v.scrollLeft,shellScroll:document.querySelector('#work .wr-canvas').scrollLeft};
  })()`);
  assert(keyboardScroll.visible&&keyboardScroll.viewportScroll>0&&keyboardScroll.shellScroll===0,JSON.stringify({keyboardScroll}));
  for(const width of [390,600,700,844,1200]){
   await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<1024});
   await evaluate("document.querySelector('#work .wr-coordinator-details').open=true");
   const popup=await evaluate(`(()=>{const p=document.querySelector('#work .wr-coordinator-details > .wr-coordinator-summary').getBoundingClientRect();return {left:p.left,right:p.right,width:innerWidth};})()`);
   assert(popup.left>=0&&popup.right<=width,JSON.stringify({coordinatorPopup:popup}));
   await evaluate("document.querySelector('#work .wr-coordinator-details').open=false");
  }
  for(const height of [280,520]){
   await send('Emulation.setDeviceMetricsOverride',{width:1200,height,deviceScaleFactor:1,mobile:false});
   await evaluate(`[...document.querySelectorAll('#work button')].find(n=>n.textContent==='Fit graph').click()`);
   await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
   assert(await evaluate(`(()=>{const v=document.querySelector('#work .wr-viewport');return v.scrollWidth<=v.clientWidth+1&&v.scrollHeight<=v.clientHeight+1;})()`),'Fit in short viewport: '+height);
  }
  assert.deepEqual(exceptions,[]);console.log(JSON.stringify({passed:true,results,desktopPan:true,exceptions}));
 }finally{
  ws?.close();if(chrome){chrome.kill();await Promise.race([once(chrome,'exit'),pause(1000)]);}
  server.close();server.closeAllConnections();
  const target=fs.realpathSync(profile);assert.equal(path.dirname(target).toLowerCase(),temp.toLowerCase());assert(path.basename(target).startsWith('bakingmoney-graph-'));
  for(let i=0;i<10;i++){try{fs.rmSync(target,{recursive:true,force:true});break;}catch{await pause(100);}}
 }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
