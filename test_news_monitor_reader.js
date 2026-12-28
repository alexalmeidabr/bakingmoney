const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {dom,settle}=require('./news_monitor_test_support');

function readerHarness(fetcher,layout=false,media=null){
 const {document,host}=dom();
 if(layout){
  const create=document.createElement;
  let position=0;
  document.createElement=tag=>{const node=create(tag);node.clientWidth=100;node.clientHeight=100;const top=position++*50;
   node.getBoundingClientRect=()=>({left:0,top,bottom:top+40,width:100,height:40});return node;};
 }
 const company=document.createElement('div');company.id='analysis-news-panel';
 const tab=document.createElement('button');tab.id='analysis-detail-news-tab';document.body.append(company,tab);
 let disconnected=0;const calls=[],observers=[];
 const context=vm.createContext({document,URL,URLSearchParams,AbortSignal,Blob,
  fetch:async url=>{calls.push(url);return fetcher(url);},
  ResizeObserver:class{constructor(draw){observers.push(draw);}observe(){}disconnect(){disconnected++;}}});
 vm.runInContext('this.window=this;',context);
 if(media)context.matchMedia=()=>media;
 vm.runInContext(fs.readFileSync('static/work_review_graph.js','utf8'),context);
 vm.runInContext(fs.readFileSync('static/company_news.js','utf8')+';this.reader=CompanyNews;',context);
 return {document,host,company,tab,reader:context.reader,calls,disconnected:()=>disconnected,
  redraw:()=>observers.at(-1)()};
}
function response(title='News',agents=[]){return new Response(JSON.stringify({story:{title,status:'no_change',development:'developing',summary:'Summary',revision:1,sources:[],agents},history:[]}));}

test('News renderer redraws arrows across desktop/mobile without replacing cards and cleans up listeners',async()=>{
 const listeners=new Set(),media={matches:true,addEventListener:(_,fn)=>listeners.add(fn),removeEventListener:(_,fn)=>listeners.delete(fn)};
 const agents=[{id:'a',label:'Evidence',stage:'Evidence',state:'completed',inputs:[],artifacts:[]},
  {id:'b',label:'Lead',stage:'lead',state:'completed',inputs:[{agent_id:'a',artifact_names:[]}],artifacts:[]}];
 const h=readerHarness(()=>response('Disclosure',agents),true,media);
 await h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 const viewport=h.host.querySelector('.news-viewport'),card=h.host.querySelector('.news-node');
 const edge=()=>h.host.querySelector('svg').querySelectorAll('path').find(p=>p.getAttribute('marker-end'));
 const first=edge().getAttribute('d');viewport.scrollLeft=40;viewport.scrollTop=70;
 media.matches=false;for(const listener of listeners)listener();
 assert.notEqual(edge().getAttribute('d'),first);assert.equal(h.host.querySelector('.news-node'),card);
 assert.equal(viewport.scrollLeft,40);assert.equal(viewport.scrollTop,70);
 media.matches=true;for(const listener of listeners)listener();assert.equal(edge().getAttribute('d'),first);
 h.reader.closeMonitorStory();assert.equal(listeners.size,0);
});

for(const monitor of [true,false])test(`${monitor?'Monitor':'Company'} displays current running remediation separately from factual blockers`,async()=>{
 const fixture=require('./tests/fixtures/meta_review_revision75_presentation.json');
 const blockers=Object.values(fixture.run.blockers).filter(b=>b.category==='evidence_amendment');
 const story={id:'event',title:'META review',status:'blocked',development:'developing',revision:1,sources:[],agents:[],
  review_execution:{presentation_label:'Running – resolving blockers',execution_elapsed_seconds:5155,total_elapsed_seconds:90061,
   execution_time_quality:'estimated',unresolved_blockers:blockers,failures:[{kind:'infrastructure_interruption',invocation:'old-host',reason:'Old outage',last_progress_at:1,elapsed_seconds:45}]}};
 const h=readerHarness(url=>new Response(JSON.stringify(url.includes('/stories/')?{story,history:[]}:{stories:[story]})));
 const host=monitor?h.host:h.company;
 if(monitor) await h.reader.openMonitorStory(host,'META','event',()=>{},()=>{});
 else {h.reader.setCompany('META');h.reader.open();await settle();
  assert.match(visibleText(host),/Work review: Running – resolving blockers/);
  host.querySelectorAll('button').find(n=>n.textContent==='META review').click();await settle();}
 assert.match(visibleText(host),/Work review: Running – resolving blockers/);
 assert.match(visibleText(host),/dividend date contradicts its primary source/);
 assert.match(visibleText(host),/01h 25m 55s \(estimated\)/);
 assert.match(visibleText(host),/25h 01m 01s/);
 assert.doesNotMatch(visibleText(host),/old-host|Old outage|review was interrupted/);
 assert.match(host.querySelector('.news-execution-log').textContent,/Old outage/);
 h.reader.close();
});

function visibleText(node) {
 if(node.tagName==='details'&&!node.open)return node.querySelector('summary')?.textContent||'';
 return node.ownText+node.children.map(visibleText).join(' ');
}
for(const monitor of [true,false])test(`${monitor?'Monitor':'Company'} list/header keep technical records in the collapsed execution log`,async()=>{
 const story={id:'event',title:'Acquisition announcement',status:'blocked',development:'developing',revision:2,
  news_summary:'The issuer completed an acquisition.',decision_summary:'Review blocked by an error linking recovery records.',
  summary:'Original progress: hash_123',reason:'HTTP400 archive pins differ',next_check:'Retry invocation_a',
  execution_log:'Technical <script>alert(1)</script>',review_run_id:'run_123',sources:[],agents:[],
  review_execution:{failures:[{kind:'infrastructure_interruption',invocation:'worker_a',reason:'host offline',last_progress_at:1,elapsed_seconds:45}]}};
 const h=readerHarness(url=>new Response(JSON.stringify(url.includes('/stories/')?{story,history:[]}:{stories:[story]})));
 const host=monitor?h.host:h.company;
 if(monitor) await h.reader.openMonitorStory(host,'MU','event',()=>{},()=>{});
 else {h.reader.setCompany('MU');h.reader.open();await settle();
  assert.match(visibleText(host),/issuer completed an acquisition/);
  assert.match(visibleText(host),/Review blocked by an error linking recovery records/);
  assert.doesNotMatch(visibleText(host),/hash_123|HTTP400|invocation_a/);
  host.querySelectorAll('button').find(n=>n.textContent==='Acquisition announcement').click();await settle();}
 const log=host.querySelector('.news-execution-log');assert(log);assert(!log.open);
 assert.match(visibleText(host),/issuer completed an acquisition/);assert.match(visibleText(host),/Review blocked by an error linking recovery records/);
 assert.match(visibleText(host),/interrupted by an execution-environment problem/);
 assert.doesNotMatch(visibleText(host),/hash_123|HTTP400|invocation_a|run_123|worker_a|host offline|<script>/);
 assert.match(log.textContent,/hash_123/);assert.match(log.textContent,/HTTP400/);assert.match(log.textContent,/Retry invocation_a/);
 assert.match(log.textContent,/<script>alert\(1\)<\/script>/);assert.equal(log.querySelectorAll('script').length,0);
 log.open=true;assert.match(visibleText(host),/worker_a/);assert.match(visibleText(host),/Journal record/);
 assert(log.querySelectorAll('details').some(n=>n.querySelector('summary').textContent==='Story revision history'));
 h.reader.close();
});

for(const monitor of [true,false])for(const [kind,message] of [
 ['infrastructure_interruption','The review was interrupted by an execution-environment problem.'],
 ['missing_artifacts','Required review files are missing or unavailable.'],
 ['analytical_validation','The review has unresolved analytical findings.'],
 ['stall','The review has stopped making progress.']
])test(`${monitor?'Monitor':'Company'} reader preserves ${kind} in the list/header`,async()=>{
 const story={id:'event',title:'News event',status:'blocked',development:'developing',revision:1,
  news_summary:'The issuer announced a transaction.',decision_summary:'Financial review remains incomplete.',sources:[],agents:[],
  review_execution:{failures:[{kind,invocation:'worker_a',reason:'Technical hash_123',last_progress_at:1,elapsed_seconds:45}]}};
 const h=readerHarness(url=>new Response(JSON.stringify(url.includes('/stories/')?{story,history:[]}:{stories:[story]})));
 const host=monitor?h.host:h.company;
 if(monitor) await h.reader.openMonitorStory(host,'MU','event',()=>{},()=>{});
 else {h.reader.setCompany('MU');h.reader.open();await settle();
  assert(visibleText(host).includes(message));
  if(kind!=='infrastructure_interruption')assert.doesNotMatch(visibleText(host),/interrupted|interruption/);
  host.querySelectorAll('button').find(n=>n.textContent==='News event').click();await settle();}
 assert(visibleText(host).includes(message));
 assert.match(visibleText(host),/Financial review remains incomplete/);
 assert.doesNotMatch(visibleText(host),/worker_a|hash_123/);
 if(kind!=='infrastructure_interruption')assert.doesNotMatch(visibleText(host),/interrupted|interruption/);
 const log=host.querySelector('.news-execution-log');assert(!log.open);
 assert.match(log.textContent,/worker_a/);assert.match(log.textContent,/Technical hash_123/);
 h.reader.close();
});

const panActor={id:'a',label:'Evidence agent',stage:'Evidence',state:'completed',inputs:[],artifacts:[]};
for(const monitor of [true,false])for(const [state,label] of [['active','Active - recorded task'],['waiting','Waiting'],['interrupted','Interrupted - recorded infrastructure failure'],['completed','Completed']])
 test(`${monitor?'News Monitor':'Company News'} separates recorded ${state} coordination from completed tasks`,async()=>{
  const actors=[{id:'task',label:'Prepare full verifier inputs',kind:'coordinator',stage:'preparation',state:'completed',
   started_at:'2026-12-27T10:00:00Z',ended_at:'2026-12-27T10:01:00Z',inputs:[],artifacts:[]},
   {id:'lead',label:'Lead analytical decision',stage:'lead',state:'running',inputs:[{agent_id:'task',artifact_names:[]}],artifacts:[]}];
  const story={title:'News event',status:'blocked',development:'developing',revision:1,sources:[],agents:actors,
   review_execution:{coordinator:{status:state,label,reason:'Recorded fixture state',task_count:1,historical_task_count:0,as_of_revision:87,
    latest_activity:{label:'Verifier output contract registered',revision:87,at:1}}}};
  const h=readerHarness(url=>new Response(JSON.stringify(url.includes('/stories/')?{story,history:[]}:{stories:[{...story,id:'event'}]})),true);
  const host=monitor?h.host:h.company;
  if(monitor)await h.reader.openMonitorStory(host,'META','event',()=>{},()=>{});
  else {h.reader.setCompany('META');h.reader.open();await settle();host.querySelectorAll('button').find(n=>n.textContent==='News event').click();await settle();}
  assert.equal(host.querySelector('.wr-coordinator-status').textContent,label);
  assert.match(host.querySelector('.wr-coordinator-latest').textContent,/Verifier output contract registered.*Revision 87/);
  const task=host.querySelector('.wr-coordinator-task');assert.equal(task.querySelector('.wr-kind').textContent,'Coordinator task');
  assert.match(task.textContent,/Completed.*00h 01m 00s/);
  const edges=()=>host.querySelector('svg').querySelectorAll('path').filter(n=>n.getAttribute('marker-end'));
  assert.equal(edges().length,1);
  // Browsers return a NodeList, which is iterable but has no Array.find method.
  const coordinator=host.querySelector('.wr-coordinator-summary');
  const query=coordinator.querySelectorAll.bind(coordinator);
  coordinator.querySelectorAll=selector=>{
   const nodes=query(selector);
   return {...nodes,length:nodes.length,item:index=>nodes[index]||null,
    forEach:nodes.forEach.bind(nodes),[Symbol.iterator]:nodes[Symbol.iterator].bind(nodes)};
  };
  assert.equal(coordinator.querySelectorAll('button').find,undefined);
  const click=name=>host.querySelectorAll('button').find(n=>n.textContent===name).click();
  click('Collapse coordinator tasks');assert.match(host.querySelector('.news-graph').className,/wr-tasks-collapsed/);assert.equal(edges().length,1);
  task.querySelector('button').click();assert.match(h.document.body.querySelector('dialog').textContent,/Coordinator task.*Completed/);
  h.document.body.querySelector('dialog').querySelector('button').click();
  click('Expand coordinator tasks');click('Hide coordinator & system steps');
  assert.equal(host.querySelectorAll('.wr-coordinator-task').length,0);
  assert(host.querySelector('.wr-analytical-review'),'Lead is distinct and remains visible');
  click('Show coordinator & system steps');assert.equal(host.querySelectorAll('.wr-coordinator-task').length,1);
  h.reader.close();
 });

test('historical News revision never borrows current linked coordinator status and legacy coordinator tasks keep originals',async()=>{
 const actor={id:'coordinator',stage:'source_verification',label:'Coordinator — verify source pins',state:'completed',inputs:[],
  artifacts:[{name:'original.txt',sha256:'abc',bytes:5,origin_revision:1}]};
 const story={title:'Old news',status:'blocked',development:'developing',revision:1,sources:[],agents:[actor],
  review_execution:{coordinator:{status:'active',label:'Active - recorded task',task_count:1,historical_task_count:0,as_of_revision:100}}};
 const h=readerHarness(url=>new Response(JSON.stringify(url.includes('/artifacts/')?{sha256:'abc',bytes:5,content:'Brief'}:
  {story,history:[{revision:1,status:'blocked',updated_at:'2026-12-27T10:00:00Z'}]})));
 await h.reader.openMonitorStory(h.host,'META','event',()=>{},()=>{});
 h.host.querySelectorAll('button').find(n=>n.textContent.startsWith('Revision 1')).click();await settle();
 assert.equal(h.host.querySelector('.wr-coordinator-status').textContent,'Status not recorded');
 const task=h.host.querySelector('.wr-coordinator-task');assert.equal(task.querySelector('.wr-kind').textContent,'Coordinator task');
 h.host.querySelectorAll('button').find(n=>n.textContent==='Collapse coordinator tasks').click();task.querySelector('button').click();await settle();
 assert.match(h.document.body.querySelector('dialog').textContent,/Brief/);
 assert.equal(h.calls.at(-1),'/api/company-news/META/stories/event/artifacts/coordinator/original.txt?revision=1');
 assert.equal(h.document.body.querySelector('dialog').querySelector('a').hidden,false);h.reader.close();
});

function pointer(viewport,name,extra={}) {
 const event={target:viewport,pointerId:1,isPrimary:true,pointerType:'mouse',button:0,buttons:1,clientX:200,clientY:180,
  prevented:false,stopped:false,preventDefault(){this.prevented=true;},stopImmediatePropagation(){this.stopped=true;},...extra};
 viewport.dispatch(name,event);return event;
}

for(const monitor of [true,false])test(`${monitor?'News Monitor':'Company News'} pans cards and background in compact and expanded views`,async()=>{
 const h=readerHarness(url=>url.includes('/stories/')?response('Disclosure',[panActor]):new Response(JSON.stringify({stories:[{id:'event',title:'Open event',status:'no_change',summary:'Summary'}]})));
 const host=monitor?h.host:h.company;
 if(monitor) await h.reader.openMonitorStory(host,'MU','event',()=>{},()=>{});
 else {h.reader.setCompany('MU');h.reader.open();await settle();host.querySelectorAll('button').find(n=>n.textContent==='Open event').click();await settle();}
 const viewport=host.querySelector('.news-viewport'),card=host.querySelector('.news-node');
 viewport.scrollLeft=120;viewport.scrollTop=250;
 for(const expanded of [false,true]) {
  if(expanded) host.querySelectorAll('button').find(n=>n.textContent==='Expand graph').click();
  const left=viewport.scrollLeft,top=viewport.scrollTop;
  assert.equal(pointer(viewport,'pointerdown',{target:expanded?viewport:card}).prevented,true);
  assert.equal(viewport.captured,1);assert.equal(h.document.activeElement,viewport);
  pointer(viewport,'pointermove',{clientX:198,clientY:179});
  assert.equal(viewport.scrollLeft,left);assert.equal(viewport.scrollTop,top);
  pointer(viewport,'pointermove',{clientX:150,clientY:100});
  assert.equal(viewport.scrollLeft,left+50);assert.equal(viewport.scrollTop,top+80);
  assert.equal(viewport.classList.contains('wr-panning'),true);
  pointer(viewport,'pointerup');assert.equal(viewport.captured,null);
  assert.equal(viewport.classList.contains('wr-panning'),false);
  assert.equal(pointer(viewport,'click').stopped,true);assert.equal(pointer(viewport,'click').stopped,false);
 }
 h.reader.close();
});

test('News graph preserves details buttons, native touch and scrollbars after panning',async()=>{
 const h=readerHarness(()=>response('Disclosure',[panActor]));
 await h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 const viewport=h.host.querySelector('.news-viewport'),info=h.host.querySelector('.news-node').querySelector('button');
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:100});pointer(viewport,'pointerup');
 for(const extra of [{target:info},{pointerType:'touch'},{button:2},{isPrimary:false},{clientX:601},{clientY:401},{clientX:0},{clientY:0}]) {
  assert.equal(pointer(viewport,'pointerdown',extra).prevented,false);assert.equal(viewport.captured,null);
 }
 assert.equal(pointer(viewport,'click',{target:info}).stopped,false);
 info.click();assert.equal(h.document.body.querySelector('dialog').open,true);
 h.reader.closeMonitorStory();
});

test('News graph ends cancelled drags and releases capture when navigating to another story',async()=>{
 const h=readerHarness(()=>response('Disclosure',[panActor]));
 await h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 const viewport=h.host.querySelector('.news-viewport');
 for(const end of ['pointercancel','lostpointercapture','buttons']) {
  pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{pointerId:2,clientY:50});assert.equal(viewport.captured,1);
  pointer(viewport,'pointermove',{clientY:100});
  if(end==='lostpointercapture')viewport.releasePointerCapture(1);
  else pointer(viewport,end==='buttons'?'pointermove':end,{buttons:0});
  assert.equal(viewport.captured,null);assert.equal(viewport.classList.contains('wr-panning'),false);
  const top=viewport.scrollTop;pointer(viewport,'pointermove',{clientY:10});assert.equal(viewport.scrollTop,top);
 }
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:100});
 await h.reader.openMonitorStory(h.host,'NVDA','other',()=>{},()=>{});
 assert.equal(viewport.captured,null);assert.equal(viewport.classList.contains('wr-panning'),false);
 const next=h.host.querySelector('.news-viewport');assert.notEqual(next,viewport);
 assert.equal(next.scrollLeft,0);assert.equal(next.scrollTop,0);
 pointer(next,'pointerdown');h.reader.closeMonitorStory();assert.equal(next.captured,null);
});

test('versioned shared panning module loads before the News reader',()=>{
 const html=fs.readFileSync('static/index.html','utf8');
 assert(html.indexOf('src="/static/work_review_graph.js')<html.indexOf('src="/static/company_news.js'));
 assert.match(html,/src="\/static\/work_review_graph.js\?v=[^"]+"/);
 assert.match(html,/src="\/static\/company_news.js\?v=[^"]+"/);
});

test('shared reader ignores a late monitor story after returning to company News',async()=>{
 let finish;const h=readerHarness(url=>url.includes('/stories/')?new Promise(resolve=>finish=resolve):new Response(JSON.stringify({stories:[],latest_scan:null})));
 const pending=h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 h.reader.closeMonitorStory();h.reader.setCompany('NVDA');h.reader.open();await settle();
 const before=h.company.textContent;finish(response('Old MU story'));await pending;
 assert.equal(h.company.textContent,before);assert.match(before,/NVDA News/);assert.doesNotMatch(before,/Old MU/);
 assert(h.calls.at(-1).startsWith('/api/company-news/NVDA?'));assert.equal(h.tab.disabled,false);h.reader.close();
});

test('compact graph keeps parallel steps visible and opens details for steps without files',async()=>{
 const actors=[{id:'a',label:'Novelty reviewer',stage:'Novelty',state:'completed',summary:'Long evidence summary',inputs:[],artifacts:[]},
  {id:'b',label:'Impact reviewer',stage:'Impact',state:'completed',summary:'Independent impact conclusion',inputs:[],artifacts:[]}];
 const h=readerHarness(()=>response('Disclosure',actors));
 await h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 const graph=h.host.querySelector('.news-graph');
 assert.equal(graph.querySelectorAll('.news-node').length,2);
 assert.equal(graph.querySelectorAll('details').length,0);
 assert.doesNotMatch(graph.textContent,/Long evidence summary/);
 const info=graph.querySelectorAll('button')[0];info.click();
 const dialog=h.document.body.querySelector('dialog');
 assert.equal(dialog.open,true);assert.match(dialog.textContent,/Long evidence summary/);
 assert.match(dialog.textContent,/No output files recorded/);assert.equal(h.calls.length,1);
 dialog.querySelectorAll('button').find(n=>n.textContent==='Close').click();
 assert.equal(h.document.activeElement,info);
 const expand=h.host.querySelectorAll('button').find(n=>n.textContent==='Expand graph');expand.click();
 assert.equal(expand.getAttribute('aria-pressed'),'true');
 for(const fn of h.document.listeners.keydown)fn({key:'Escape'});
 assert.equal(expand.getAttribute('aria-pressed'),'false');
 h.reader.closeMonitorStory();assert.equal(h.document.listeners.keydown.length,0);assert.equal(h.disconnected(),1);
});

test('graph info preserves pinned file previews and recorded handoff styles',async()=>{
 const actors=[{id:'a',label:'Evidence reviewer',stage:'Evidence',state:'completed',inputs:[],artifacts:[{name:'brief.txt',sha256:'abc',bytes:5,origin_revision:1}]},
  {id:'b',label:'Impact reviewer',stage:'Impact',state:'completed',inputs:[{agent_id:'a',artifact_names:['brief.txt']}],artifacts:[]},
  {id:'c',label:'Coordinator decision',stage:'Decision',state:'completed',inputs:[{agent_id:'b',artifact_names:[]}],artifacts:[]}];
 const h=readerHarness(url=>url.includes('/artifacts/')?new Response(JSON.stringify({sha256:'abc',bytes:5,content:'Brief'})):response('Disclosure',actors),true);
 await h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 const edges=h.host.querySelector('svg').querySelectorAll('path').filter(n=>n.getAttribute('marker-end'));
 assert.deepEqual(edges.map(n=>n.dataset.kind),['handoff','dependency']);
 h.host.querySelector('.news-node').querySelector('button').click();await settle();
 const dialog=h.document.body.querySelector('dialog');assert.match(dialog.textContent,/Brief/);
 assert.equal(h.calls.at(-1),'/api/company-news/MU/stories/event/artifacts/a/brief.txt?revision=1');
 const download=dialog.querySelectorAll('a')[0];assert.equal(download.download,'brief.txt');assert.equal(download.hidden,false);
 h.reader.closeMonitorStory();assert.equal(dialog.open,false);
});

test('monitor reader keeps its back destination and releases graph observers',async()=>{
 const actor={id:'a',label:'Evidence agent',stage:'Evidence',state:'completed',inputs:[],artifacts:[]};
 const h=readerHarness(()=>response('Disclosure',[actor]));let back=0,company;
 await h.reader.openMonitorStory(h.host,'MU','event',()=>back++,symbol=>company=symbol);
 assert.match(h.host.textContent,/Disclosure/);assert.match(h.host.textContent,/Evidence agent/);
 h.host.querySelectorAll('button').find(n=>n.textContent.includes('News Monitor')).click();assert.equal(back,1);
 h.host.querySelectorAll('button').find(n=>n.textContent==='Open company analysis').click();assert.equal(company,'MU');
 h.reader.closeMonitorStory();assert.equal(h.disconnected(),1);assert.equal(h.reader.active,false);assert.equal(h.tab.disabled,true);
});

for(const monitorFirst of [true,false])test(`graph markers stay local when opening ${monitorFirst?'monitor then company':'company then monitor'} News`,async()=>{
 const agents=[{id:'a',label:'Evidence agent',stage:'Evidence',state:'completed',inputs:[],artifacts:[]},
  {id:'b',label:'Decision agent',stage:'Decision',state:'completed',inputs:[{agent_id:'a',artifact_names:[]}],artifacts:[]}];
 const h=readerHarness(url=>url.includes('/stories/')?response('Disclosure',agents):new Response(JSON.stringify({stories:[{id:'event',title:'Open event',status:'no_change',summary:'Summary'}]})),true);
 const companyStory=async()=>{h.reader.setCompany('MU');h.reader.open();await settle();
  h.company.querySelectorAll('button').find(n=>n.textContent==='Open event').click();await settle();};
 const monitorStory=()=>h.reader.openMonitorStory(h.host,'NVDA','event',()=>{},()=>{});
 if(monitorFirst){await monitorStory();h.reader.closeMonitorStory();h.host.classList.add('hidden');await companyStory();}
 else {await companyStory();h.reader.setCompany(null);await monitorStory();}
 function verify(){
  const graphs=[h.host.querySelector('svg'),h.company.querySelector('svg')];
  const ids=graphs.map(graph=>graph.querySelector('marker').getAttribute('id'));
  assert.equal(new Set(ids).size,2,'retained graphs must have unique SVG marker IDs');
  graphs.forEach((graph,index)=>{
   const edges=graph.querySelectorAll('path').filter(path=>path.getAttribute('marker-end'));
   assert.equal(edges.length,1);
   assert.equal(edges[0].getAttribute('marker-end'),`url(#${ids[index]})`);
   assert.equal(h.document.body.querySelectorAll('marker').find(marker=>marker.getAttribute('id')===ids[index]),graph.querySelector('marker'));
  });
  return ids;
 }
 const before=verify();h.redraw();assert.deepEqual(verify(),before,'resizing keeps the graph marker ID stable');h.reader.close();
});

