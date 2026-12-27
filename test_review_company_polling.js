const test = require('node:test');
const assert = require('node:assert/strict');
const {install} = require('./static/review_progress.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const reply = runs => new Response(JSON.stringify({runs}), {status:200});
const run = status => ({status, stages:{lead:{status:'running',health:'ok',message:'Research'}}});

test('company history is default and discovers new work while the graph is open',async()=>{
 const api=require('./static/work_review_graph');let rendered,active=false;
 const record=()=>({id:'challenge',symbol:'MU',base_version_id:7,status:active?'running':'completed',
   review_outcome:active?'re_evaluation_required':'no_change',stages:{save:{}},workflow:{nodes:[],edges:[]}});
 const graphAPI={...api,create:()=>({clear(){},render:(r,c)=>rendered={r,c}})};
 const h=harness(async url=>url==='/api/review-runs/challenge'?new Response(JSON.stringify({run:record()})):
   reply([{id:'challenge',symbol:'MU',status:record().status}]),graphAPI);
 await h.controller.showCompany('MU',7);
 assert.match(h.calls[0].url,/summary=1/);assert.doesNotMatch(h.calls[0].url,/version_id=/);
 assert.equal(rendered.r.id,'challenge');assert.equal(rendered.c.mode,'company');assert.equal(h.timers.size,0);
 await h.toggle(true);assert.equal([...h.timers.values()][0].delay,15000);
 active=true;await h.tick();assert.equal(rendered.r.status,'running');
 assert.equal([...h.timers.values()][0].delay,5000);
 await h.toggle(false);assert.equal(h.timers.size,0);
});

test('a pinned history selection stays visible and rejects wrong-company detail',async()=>{
 const api=require('./static/work_review_graph');let callback,rendered;
 const old={id:'old',symbol:'MU',status:'completed',stages:{save:{}},workflow:{nodes:[],edges:[]}};
 const h=harness(async url=>url==='/api/review-runs/old'?new Response(JSON.stringify({run:old})):
   reply([{id:'new',symbol:'MU',status:'completed',workflow:{nodes:[],edges:[]}}]),
   {...api,create:(w,p,cb)=>{callback=cb;return{clear(){},render:(r,c)=>rendered={r,c}};}});
 await h.controller.showCompany('MU',7);callback('company','old');await settle();
 assert.equal(rendered.r.id,'old');assert.equal(rendered.c.selectedRunId,'old');
 old.symbol='OTHER';callback('company','old');await settle();
 assert.match(h.panel.textContent,/does not match/);
 h.controller.hideCompany();
});

function harness(fetcher=async()=>reply([run('running')]), graphAPI=null) {
 const timers=new Map(), listeners={}, calls=[];
 let next=0, active=true, detailHidden=false;
 const panel={hidden:true,textContent:''};
 const detailEvents={};const details={hidden:true,open:false,addEventListener:(name,fn)=>detailEvents[name]=fn}, summary={textContent:''};
 const document={hidden:false,visibilityState:'visible',
  getElementById:id=>id==='work-review-details'?details:id==='work-review-summary'?summary:id==='work-review-progress'?panel:id==='analysis'?{classList:{contains:()=>active}}:
   id==='analysis-detail-view'?{classList:{contains:()=>detailHidden}}:null,
  addEventListener:(name,fn)=>listeners[name]=fn};
 const win={document,fetch:async(url,init)=>{calls.push({url,init});return fetcher(url,init);},
  WorkReviewGraph:graphAPI,
  sessionStorage:{getItem:()=>null,setItem(){}},
  setTimeout:(fn,delay)=>{const id=++next;timers.set(id,{fn,delay});return id;},
  clearTimeout:id=>timers.delete(id),addEventListener:(name,fn)=>listeners[name]=fn};
 const controller=install(win);
 return {controller,document,panel,details,summary,calls,timers,
  async toggle(open){details.open=open;detailEvents.toggle?.();await settle();},
  setActive:value=>active=value,setDetailHidden:value=>detailHidden=value,
  async tick(){assert.equal(timers.size,1);const [id,timer]=timers.entries().next().value;timers.delete(id);timer.fn();await settle();},
  async visibility(hidden){document.hidden=hidden;document.visibilityState=hidden?'hidden':'visible';listeners.visibilitychange();await settle();},
  pagehide:()=>listeners.pagehide()};
}

test('empty, completed and cancelled journals are read once without a recurring timer',async()=>{
 for(const runs of [[],[run('completed')],[run('cancelled')]]) {
  const h=harness(async()=>reply(runs));await h.controller.showCompany('NU');
  assert.equal(h.calls.length,1);assert.equal(h.timers.size,0);
  assert.equal(h.panel.hidden,runs.length===0);
  await h.visibility(true);await h.visibility(false);
  assert.equal(h.calls.length,1);
 }
});

test('prepared review header awaits start and polling detects a later analytical start',async()=>{
 let started=false;
 const h=harness(async()=>reply([{...run('running'),execution_status:started?'running':'prepared',
  stages:started?run('running').stages:{evidence_assembler:{status:'pending',attempt:0}}}]));
 await h.controller.showCompany('TEST');
 assert.equal(h.summary.textContent,'Work review: Prepared – awaiting start');
 assert.match(h.panel.textContent,/Prepared – awaiting start/);
 await h.toggle(true);started=true;await h.tick();
 assert.equal(h.summary.textContent,'Work review: running');h.controller.hideCompany();
});

test('active blocker remediation and progress warnings poll at the running cadence despite legacy blocked status',async()=>{
 for(const state of ['running_resolving_blockers','running_progress_warning']) {
  const record={...run('blocked'),presentation_status:state,presentation_label:state==='running_resolving_blockers'?
   'Running – resolving blockers':'Running – progress warning'};
  const h=harness(async()=>reply([record]));await h.controller.showCompany('META',983);
  assert.equal(h.summary.textContent,'Work review: '+record.presentation_label);
  assert.equal([...h.timers.values()][0].delay,5000);h.controller.hideCompany();
 }
});

test('running reviews refresh after five seconds and stop when completed',async()=>{
 let calls=0;const h=harness(async()=>reply([run(++calls===1?'running':'completed')]));
 await h.controller.showCompany('NU');
 assert.equal([...h.timers.values()][0].delay,5000);
 await h.tick();assert.equal(h.calls.length,2);assert.equal(h.timers.size,0);
 assert.match(h.panel.textContent,/completed/);
 assert(h.calls.every(c=>c.url==='/api/review-runs?symbol=NU'&&!c.init.method));
});

test('review text starts collapsed, stays expanded during refresh and resets for another company',async()=>{
 let calls=0; const h=harness(async()=>reply([run(++calls===1?'running':'completed')]));
 await h.controller.showCompany('MU');
 assert.equal(h.details.hidden,false); assert.equal(h.details.open,false);
 assert.equal(h.summary.textContent,'Work review: running');
 h.details.open=true; await h.tick();
 assert.equal(h.details.open,true); assert.equal(h.summary.textContent,'Work review: completed');
 assert.match(h.panel.textContent,/Research/);
 await h.controller.showCompany('TEST');
 assert.equal(h.details.open,false);
 h.controller.hideCompany(); assert.equal(h.details.hidden,true);
 const empty=harness(async()=>reply([])); await empty.controller.showCompany('TEST');
 assert.equal(empty.details.hidden,true);
 const failed=harness(async()=>{throw Error('Offline');}); await failed.controller.showCompany('TEST');
 assert.equal(failed.details.hidden,false); assert.equal(failed.details.open,false);
 assert.match(failed.summary.textContent,/unavailable/);
});

test('blocked and failed resumable reviews use a slower refresh and prefer an ongoing journal',async()=>{
 for(const status of ['blocked','failed']) {
  const h=harness(async()=>reply([run('completed'),run(status)]));await h.controller.showCompany('NU');
  assert.equal([...h.timers.values()][0].delay,30000);assert.match(h.panel.textContent,new RegExp(status));
  h.controller.hideCompany();assert.equal(h.timers.size,0);
 }
});

test('navigation cancels the timer even when a hidden parent leaves the detail child unhidden',async()=>{
 const h=harness();await h.controller.showCompany('NU');h.setActive(false);await h.tick();
 assert.equal(h.calls.length,1);assert.equal(h.timers.size,0);
 const hidden=harness();hidden.setActive(false);await hidden.controller.showCompany('NU');
 assert.equal(hidden.calls.length,0);
 hidden.setActive(true);hidden.setDetailHidden(true);await hidden.controller.showCompany('NU');
 assert.equal(hidden.calls.length,0);
});

test('background tabs pause polling and resume once without duplicate requests or timers',async()=>{
 const h=harness();await h.controller.showCompany('NU');
 await h.visibility(true);assert.equal(h.timers.size,0);
 await h.visibility(false);assert.equal(h.calls.length,2);assert.equal(h.timers.size,1);
 await h.visibility(false);assert.equal(h.calls.length,2);assert.equal(h.timers.size,1);
 h.pagehide();assert.equal(h.timers.size,0);assert.equal(h.panel.hidden,true);
});

test('navigation aborts an in-flight read and a late old-company response cannot replace the new company',async()=>{
 let resolveOld;
 const h=harness(async url=>url.endsWith('NU')?new Promise(resolve=>resolveOld=resolve):reply([run('completed')]));
 const old=h.controller.showCompany('NU');const signal=h.calls[0].init.signal;
 await h.controller.showCompany('NVDA');assert.equal(signal.aborted,true);
 const text=h.panel.textContent;resolveOld(reply([run('running')]));await old;
 assert.equal(h.panel.textContent,text);assert.equal(h.timers.size,0);
 h.controller.hideCompany();await h.visibility(true);await h.visibility(false);
 assert.equal(h.calls.length,2);assert.equal(h.panel.hidden,true);
});

test('backgrounding during a read aborts it and ignores its late response',async()=>{
 let resolveOld;
 const h=harness(async()=>new Promise(resolve=>resolveOld=resolve));
 const reading=h.controller.showCompany('NU');const signal=h.calls[0].init.signal;
 await h.visibility(true);assert.equal(signal.aborted,true);
 resolveOld(reply([run('running')]));await reading;
 assert.equal(h.timers.size,0);assert.equal(h.panel.hidden,true);
});

test('status failures back off and stop after three attempts without submitting work',async()=>{
 const h=harness(async()=>{throw Error('Offline');});await h.controller.showCompany('NU');
 assert.equal([...h.timers.values()][0].delay,10000);await h.tick();
 assert.equal([...h.timers.values()][0].delay,20000);await h.tick();
 assert.equal(h.calls.length,3);assert.equal(h.timers.size,0);
 assert.match(h.panel.textContent,/unavailable.*Reopen/);
 assert(h.calls.every(c=>!c.init.method));
});

test('selected detail failures back off even when every history summary succeeds',async()=>{
 const api=require('./static/work_review_graph');
 const h=harness(async url=>url==='/api/review-runs/old'?new Response('{}',{status:503}):
  reply([{id:'old',symbol:'MU',status:'completed'}]),{...api,create:()=>({clear(){},render(){}})});
 await h.controller.showCompany('MU');await h.toggle(true);
 assert.equal([...h.timers.values()][0].delay,20000);await h.tick();
 assert.equal(h.calls.length,6);assert.equal(h.timers.size,0);
 assert.match(h.panel.textContent,/Unable to read selected review/);
 h.controller.hideCompany();
});

test('a hung read is bounded and navigation prevents its timeout from rearming polling',async()=>{
 const h=harness(async(url,{signal})=>new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(Error('Aborted')))));
 const reading=h.controller.showCompany('NU');
 assert.equal([...h.timers.values()][0].delay,15000);await h.tick();await reading;
 assert.match(h.panel.textContent,/unavailable/);assert.equal([...h.timers.values()][0].delay,10000);
 h.controller.hideCompany();assert.equal(h.timers.size,0);
});

test('company history defaults to ongoing work and Viewed version keeps saved provenance separate',async()=>{
 const api=require('./static/work_review_graph');let callback, rendered;
 const graphAPI={...api,create:(win,host,onMode)=>{callback=onMode;return {clear(){},render:(r,c)=>rendered={r,c}};}};
 const producer={id:'old',status:'completed',stages:{save:{saved_version_id:7}},workflow:{nodes:[],edges:[]}};
 const active={id:'new',status:'running',stages:{save:{}},workflow:{nodes:[],edges:[]}};
 const h=harness(async url=>reply(url.includes('version_id=')?[producer]:[active,producer]),graphAPI);
 await h.controller.showCompany('MU',7);
 assert.equal(h.calls[0].url,'/api/review-runs?symbol=MU&summary=1&limit=100');
 assert.equal(rendered.r.id,'new');assert.equal(h.timers.size,0);
 callback('viewed');await settle();
 assert.equal(h.calls[1].url,'/api/review-runs?symbol=MU&version_id=7&limit=1&include_workflow=1');
 assert.equal(rendered.r.id,'old');
 await h.toggle(true);
 callback('active');await settle();
 assert.equal(h.calls.at(-1).url,'/api/review-runs?symbol=MU&status=active&limit=1&include_workflow=1');
 assert.equal(rendered.r.id,'new');assert.equal(h.timers.size,1);
 callback('viewed');await settle();
 assert.equal(rendered.r.id,'old');assert.equal(h.timers.size,0);
});

test('a version without recorded producer keeps the mode selector available',async()=>{
 const api=require('./static/work_review_graph');let rendered;
 const h=harness(async()=>reply([]),{...api,create:()=>({clear(){},render:(r,c)=>rendered={r,c}})});
 await h.controller.showCompany('MU',99);
 assert.equal(h.panel.hidden,false);assert.equal(h.details.hidden,false);
 assert.equal(rendered.r,null);assert.equal(rendered.c.versionId,99);assert.equal(h.timers.size,0);
});

test('a collapsed graph reads once and pauses/resumes active polling on disclosure toggle',async()=>{
 const api=require('./static/work_review_graph');
 const active={id:'active',status:'running',stages:{save:{}},workflow:{nodes:[],edges:[]}};
 const h=harness(async()=>reply([active]),{...api,create:()=>({clear(){},render(){}})});
 await h.controller.showCompany('MU');assert.equal(h.calls.length,1);assert.equal(h.timers.size,0);
 await h.toggle(true);assert.equal(h.calls.length,2);assert.equal(h.timers.size,1);
 await h.toggle(false);assert.equal(h.timers.size,0);
 await h.visibility(true);await h.visibility(false);assert.equal(h.calls.length,2);
 await h.toggle(true);assert.equal(h.calls.length,3);assert.equal(h.timers.size,1);
 h.controller.hideCompany();
});

test('a queued disclosure close during version navigation cannot abort the initial summary read',async()=>{
 const api=require('./static/work_review_graph');let finish;
 const h=harness(async()=>new Promise(resolve=>finish=resolve),{...api,create:()=>({clear(){},render(){}})});
 const reading=h.controller.showCompany('MU',7);
 await h.toggle(false);assert.equal(h.calls[0].init.signal.aborted,false);
 finish(reply([{id:'producer',status:'completed',stages:{save:{saved_version_id:7}},workflow:{nodes:[],edges:[]}}]));
 await reading;assert.equal(h.details.hidden,false);assert.equal(h.panel.hidden,false);
 h.controller.hideCompany();
});
