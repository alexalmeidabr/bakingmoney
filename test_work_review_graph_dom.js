const test=require('node:test');const assert=require('node:assert/strict');
const {create}=require('./static/work_review_graph');
const crypto=require('node:crypto').webcrypto;
const settle=()=>new Promise(resolve=>setImmediate(resolve));

test('infrastructure panel discloses missing adapter, recorded checks, downtime and pause control',async()=>{
 const b=browser(async()=>new Response('{}'));let decision;
 const {infrastructurePanel}=require('./static/work_review_graph');
 const panel=infrastructurePanel(b.doc,{state:'scheduled',reason:'Host adapter unavailable',
  interrupted_at:1000,next_check_at:1300,last_interruption:'Executor offline',attempts:2,
  infrastructure_downtime_seconds:720,checks:[{at:1100,outcome:'both_unavailable',reason:'MCP and Work unavailable'}],
  notifications:[{at:1000,message:'Manual host action needed'}]},async value=>{decision=value;});
 b.host.append(panel);
 assert.match(panel.textContent,/Next check:/);assert.match(panel.textContent,/Checks: 2 \/ 5/);
 assert.match(panel.textContent,/00h 12m 00s/);assert.match(panel.textContent,/Automatic continuation unavailable/);
 assert.match(panel.textContent,/both unavailable/);assert.match(panel.textContent,/Manual host action needed/);
 const pause=panel.querySelectorAll('button').find(n=>n.textContent==='Pause recovery checks');
 pause.click();await settle();assert.equal(decision,'pause');
 const historical=infrastructurePanel(b.doc,{state:'suspended',reason:'Abandoned',attempts:2,checks:[],notifications:[]});
 assert.equal(historical.querySelectorAll('button').length,0);
});

test('targeted decision precedes the graph and preserves the initial reason and hold as text',()=>{
 const b=browser(async()=>new Response('{}'));
 const record=run();
 record.routing={intent:'news',issue_id:'quarter',revision:3,reason:'<b>Claim</b>',intake:'investigate',
   explanation:'Opening debt',hold:'Separate valuation decision'};
 b.renderer.render(record,{mode:'company'});
 const panel=b.host.querySelector('.wr-routing');
 assert.match(panel.textContent,/News .*quarter .*revision 3.*<b>Claim<\/b>.*investigate.*Opening debt.*Separate valuation/);
 assert.equal(panel.querySelector('b'),null);
 b.renderer.render({...record,routing:{...record.routing,hold:null,outcome:'no_change'}},{mode:'company'});
 assert.match(b.host.querySelector('.wr-routing').textContent,/No variable change/);
});

test('duration formatting is padded across minute, hour and multi-day boundaries',()=>{
 const {duration}=require('./static/work_review_graph');
 for(const [seconds,expected] of [[0,'00h 00m 00s'],[1,'00h 00m 01s'],[59,'00h 00m 59s'],
  [60,'00h 01m 00s'],[3599,'00h 59m 59s'],[3600,'01h 00m 00s'],[5155,'01h 25m 55s'],
  [86400,'24h 00m 00s'],[90061,'25h 01m 01s'],[360000,'100h 00m 00s']])assert.equal(duration(seconds),expected);
 for(const missing of [null,undefined,NaN,Infinity,-1])assert.equal(duration(missing),'Unavailable');
});

test('actual META fixture renders running remediation, factual blockers and separate clocks',async()=>{
 const {execFileSync}=require('node:child_process');
 const record=JSON.parse(execFileSync(process.env.PYTHON || 'python3',['tests/fixtures/project_meta_review.py'],{encoding:'utf8'}));
 const b=browser(async()=>new Response('{}'));
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.equal(b.host.querySelector('.wr-outcome'),null);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Execution runtime: \d+h \d+m \d+s \(estimated\)/);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Total elapsed time:/);
 const blockers=b.host.querySelector('.wr-blockers');
 assert.match(blockers.textContent,/dividend date contradicts its primary source/);
 assert.match(blockers.textContent,/UK interim WhatsApp access directions/);
 assert.match(blockers.textContent,/Affected stages:.*lead/);
 assert.doesNotMatch(blockers.textContent,/executor went offline/);
 assert.match(b.host.querySelector('.wr-summary').textContent,/2 running/);
 const selector=b.host.querySelectorAll('select').find(s=>s.getAttribute('aria-label')==='Review run');
 assert.match(selector.textContent,/Running – resolving blockers/);
 assert.equal(b.host.querySelectorAll('.wr-node').filter(n=>n.querySelector('.wr-status').textContent==='Running').length,2);
 const {install}=require('./static/review_progress');
 const summary={textContent:''},panel={textContent:''},details={open:false,addEventListener(){}};
 b.win.WorkReviewGraph={...require('./static/work_review_graph'),create:()=>b.renderer};
 b.doc.hidden=false;b.doc.visibilityState='visible';
 b.doc.getElementById=id=>({'work-review-summary':summary,'work-review-progress':panel,'work-review-details':details,
  analysis:{classList:{contains:()=>true}},'analysis-detail-view':{classList:{contains:()=>false}}}[id]);
 b.win.fetch=async url=>new Response(JSON.stringify(url.includes('?')?{runs:[record]}:{run:record}));
 b.win.sessionStorage={getItem:()=>null,setItem(){}};
 const controller=install(b.win);await controller.showCompany('META',983);
 assert.equal(summary.textContent,'Work review: Running – resolving blockers');
 controller.hideCompany();b.renderer.clear();
});

// Small DOM boundary double: callbacks, focus, asynchronous dialog close and
// text/tree changes remain real behavior of the renderer under test.
function browser(fetcher,onMode=()=>{},layout=false,media=null) {
 const doc={listeners:{},activeElement:null};
 class Element {
  constructor(tag){this.ownerDocument=doc;this.tagName=tag;this.children=[];this.attrs={};this.dataset={};this.className='';this.listeners={};this.open=false;this.parent=null;this.ownText='';this.scrollLeft=0;this.scrollTop=0;this.clientLeft=1;this.clientTop=1;this.clientWidth=600;this.clientHeight=400;this.captured=null;}
  get textContent(){return this.ownText+this.children.map(n=>n.textContent).join('');}
  set textContent(text){this.ownText=String(text);this.children=[];}
  get isConnected(){return this===doc.body||Boolean(this.parent?.isConnected);}
  append(...nodes){for(const node of nodes){node.parent=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children.forEach(n=>n.parent=null);this.children=[];this.ownText='';this.append(...nodes);}
  setAttribute(name,value){this.attrs[name]=String(value);}
  getAttribute(name){return this.attrs[name];}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  dispatch(name,event={}){for(const fn of this.listeners[name]||[])fn(event);}
  click(){this.focus();this.dispatch('click');}
  focus(){doc.activeElement=this;}
  remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null;}}
  showModal(){this.open=true;}
  close(){this.open=false;queueMicrotask(()=>this.dispatch('close'));}
  getBoundingClientRect(){return {left:0,top:0,width:0,height:0};}
  closest(selector){return selector.split(',').some(s=>s.trim()===this.tagName||s.trim().startsWith('.')&&this.className.split(' ').includes(s.trim().slice(1))||s.trim()==='[role="button"]'&&this.attrs.role==='button'||s.trim()==='[contenteditable]'&&'contenteditable' in this.attrs)?this:this.parent?.closest(selector)||null;}
  setPointerCapture(id){this.captured=id;}
  hasPointerCapture(id){return this.captured===id;}
  releasePointerCapture(id){if(this.captured===id){this.captured=null;this.dispatch('lostpointercapture',{pointerId:id});}}
  get classList(){return {add:n=>this.className+=' '+n,remove:n=>this.className=this.className.split(' ').filter(x=>x!==n).join(' '),toggle:(n,on)=>{this.classList.remove(n);if(on)this.classList.add(n);}};}
  querySelectorAll(selector){const match=n=>selector[0]==='.'?n.className.split(' ').includes(selector.slice(1)):
    selector==='[data-workflow-node]'?Boolean(n.dataset.workflowNode):n.tagName===selector;
   return this.children.flatMap(n=>[...(match(n)?[n]:[]),...n.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
 }
 let placement=0;
 doc.createElement=tag=>{const n=new Element(tag);if(layout){const top=placement++*50;
  n.getBoundingClientRect=()=>({left:0,top,bottom:top+40,width:100,height:40});}return n;};
 doc.createElementNS=(ns,tag)=>doc.createElement(tag);
 doc.createTextNode=text=>{const n=new Element('#text');n.textContent=text;return n;};
 doc.addEventListener=(name,fn)=>(doc.listeners[name]??=[]).push(fn);
 doc.dispatch=(name,event)=>{for(const fn of doc.listeners[name]||[])fn(event);};
 doc.body=new Element('body');doc.activeElement=doc.body;
 const host=new Element('div');doc.body.append(host);
 const win={document:doc,fetch:fetcher,crypto,setTimeout,clearTimeout};
 if(media)win.matchMedia=()=>media;
 const renderer=create(win,host,onMode);
 const button=name=>host.querySelectorAll('button').find(n=>n.textContent===name||n.getAttribute('aria-label')===name);
 return {doc,host,win,renderer,button};
}
function run(id='run') {return {id,symbol:'MU',base_version_id:1,status:'running',stages:{save:{}},workflow:{nodes:[
 {id:'a',kind:'agent',label:'Author',status:'completed',artifacts:[]},
 {id:'b',kind:'system',label:'Save',status:'pending',artifacts:[]}
],edges:[]}};}

test('graph keeps clocks fixed and coordinator details collapsed while duplicate notices are omitted',()=>{
 const b=browser(async()=>new Response('{}'));
 const record=run();record.execution_elapsed_seconds=2648;record.total_elapsed_seconds=2869;
 record.execution_time_note='Based on recorded lifecycle transitions; unrecorded host/queue time is unknown.';
 record.progress_warning_nodes=['a'];
 b.renderer.render(record,{mode:'company'});
 const frame=b.host.querySelector('.wr-graph-frame'),viewport=frame.querySelector('.wr-viewport');
 assert.match(frame.querySelector('.wr-runtime').textContent,/Execution runtime: 00h 44m 08s.*Total elapsed time: 00h 47m 49s/);
 assert.equal(viewport.querySelector('.wr-runtime'),null);
 assert.equal(viewport.querySelector('.wr-coordinator-summary'),null);
 const details=frame.querySelector('.wr-coordinator-details');
 assert.equal(details.open,false);assert(details.querySelector('.wr-coordinator-summary'));
 assert.equal(b.host.querySelectorAll('.wr-coordinator-summary').length,1);
 assert.equal(b.host.querySelector('.wr-outcome'),null);
 assert.doesNotMatch(b.host.textContent,/Based on recorded lifecycle transitions|Recorded workers have stale/);
 viewport.scrollLeft=80;viewport.scrollTop=100;
 b.renderer.render({...record,total_elapsed_seconds:2870},{mode:'company'});
 assert.equal(b.host.querySelector('.wr-viewport').scrollLeft,80);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/00h 47m 50s/);
 b.renderer.clear();
});

test('polling preserves keyboard focus on graph controls and coordinator disclosure state; navigation resets it',()=>{
 const b=browser(async()=>new Response('{}')),record=run();
 b.renderer.render(record,{mode:'company'});
 b.button('Zoom in').click();b.renderer.render(record,{mode:'company'});
 assert.equal(b.doc.activeElement,b.button('Zoom in'));
 const details=b.host.querySelector('.wr-coordinator-details');details.open=true;details.dispatch('toggle');
 details.querySelector('summary').focus();b.renderer.render(record,{mode:'company'});
 assert.equal(b.host.querySelector('.wr-coordinator-details').open,true);
 assert.equal(b.doc.activeElement,b.host.querySelector('.wr-coordinator-details').querySelector('summary'));
 b.renderer.render(run('different'),{mode:'company'});
 assert.equal(b.host.querySelector('.wr-coordinator-details').open,false);
 b.renderer.clear();
});

test('focus reveals clipped cards through the outer viewport without scrolling the canvas',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'company'});
 const v=b.host.querySelector('.wr-viewport'),card=b.host.querySelector('.wr-node');
 v.clientLeft=0;v.clientTop=0;v.clientWidth=600;v.clientHeight=400;
 v.getBoundingClientRect=()=>({left:10,top:20});
 card.getBoundingClientRect=()=>({left:850,right:1050,top:500,bottom:600});
 v.dispatch('focusin',{target:card});
 assert.equal(v.scrollLeft,440);assert.equal(v.scrollTop,180);
 card.getBoundingClientRect=()=>({left:-100,right:100,top:-60,bottom:40});
 v.dispatch('focusin',{target:card});
 assert.equal(v.scrollLeft,330);assert.equal(v.scrollTop,100);
 // A polling render restores focus with preventScroll before installing reveal.
 card.focus();b.renderer.render(run(),{mode:'company'});
 assert.equal(b.host.querySelector('.wr-viewport').scrollLeft,330);
 assert.equal(b.host.querySelector('.wr-viewport').scrollTop,100);
 b.renderer.clear();
});

test('selection highlights only the card and incident arrows, survives refresh and ignores inspectors',()=>{
 const b=browser(async()=>new Response('{}'),()=>{},true),record=run();
 record.workflow.nodes=['a','b','c','d'].map(id=>({id,kind:'agent',label:id,status:'completed',artifacts:[]}));
 record.workflow.edges=[{source:'a',target:'b',kind:'handoff',artifacts:[]},
  {source:'b',target:'c',kind:'dependency',artifacts:[]},{source:'d',target:'c',kind:'dependency',artifacts:[]}];
 const card=id=>b.host.querySelectorAll('.wr-node').find(n=>n.dataset.workflowCard===id);
 const arrows=()=>b.host.querySelectorAll('.wr-connected');
 const selected=()=>b.host.querySelectorAll('.wr-selected');
 b.renderer.render(record,{mode:'company'});
 let viewport=b.host.querySelector('.wr-viewport');
 viewport.dispatch('click',{target:card('b').querySelector('strong')});
 assert.deepEqual(selected().map(n=>n.dataset.workflowCard),['b']);assert.equal(arrows().length,2);
 viewport.dispatch('click',{target:card('b').querySelector('button')});assert.equal(arrows().length,2);
 viewport.dispatch('click',{target:arrows()[0]});assert.equal(arrows().length,2);
 card('b').focus();b.renderer.render({...record,revision:2},{mode:'company'});
 assert.equal(card('b').getAttribute('aria-current'),'true');assert.equal(arrows().length,2);
 assert.equal(b.doc.activeElement,card('b'));
 viewport=b.host.querySelector('.wr-viewport');
 viewport.dispatch('click',{target:card('a')});assert.equal(arrows().length,1);
 // Pan captures a stationary pointer; native clicks can target the viewport.
 b.doc.elementFromPoint=()=>card('b').querySelector('strong');
 viewport.dispatch('click',{target:viewport,clientX:100,clientY:100});assert.equal(arrows().length,2);
 viewport.dispatch('click',{target:viewport,clientX:100,clientY:100});assert.equal(selected().length,0);
 viewport.dispatch('keydown',{target:card('c'),key:'Enter',preventDefault(){},stopPropagation(){}});
 assert.equal(arrows().length,2);
 viewport.dispatch('keydown',{target:card('c'),key:'Escape',preventDefault(){},stopPropagation(){}});
 assert.equal(selected().length,0);assert.equal(arrows().length,0);
 viewport.dispatch('click',{target:card('b')});
 b.renderer.render({...record,id:'another'},{mode:'company'});assert.equal(selected().length,0);
 b.renderer.clear();
});

test('Work renderer redraws arrow direction on resize without replacing cards or losing scroll',()=>{
 const listeners=new Set(),media={matches:true,addEventListener:(_,fn)=>listeners.add(fn),removeEventListener:(_,fn)=>listeners.delete(fn)};
 const b=browser(async()=>new Response('{}'),()=>{},true,media);
 const current=run();current.workflow.edges=[{source:'a',target:'b',kind:'dependency',artifacts:[]}];
 b.renderer.render(current,{mode:'company'});
 const viewport=b.host.querySelector('.wr-viewport'),card=b.host.querySelector('.wr-node');
 const paths=()=>b.host.querySelector('svg').querySelectorAll('path').filter(p=>p.getAttribute('marker-end'));
 const first=paths()[0].getAttribute('d');viewport.scrollLeft=40;viewport.scrollTop=70;
 media.matches=false;for(const listener of listeners)listener();
 assert.notEqual(paths()[0].getAttribute('d'),first);assert.equal(b.host.querySelector('.wr-node'),card);
 assert.equal(viewport.scrollLeft,40);assert.equal(viewport.scrollTop,70);
 media.matches=true;for(const listener of listeners)listener();assert.equal(paths()[0].getAttribute('d'),first);
 b.renderer.render(current,{mode:'company'});assert.equal(listeners.size,1);
 b.renderer.clear();assert.equal(listeners.size,0);
});

test('evidence correction shows running label, exact finding, proposal, gap and independent outcome',()=>{
 const b=browser(async()=>new Response('{}'));
 const record=run();record.presentation_label='Running \u2013 correcting evidence';
 record.workflow.nodes=[{id:'correction:one',kind:'coordinator',origin:'correction',label:'Evidence correction',
  status:'pending',attempt:1,artifacts:[],correction:{finding_id:'VF01',path:'/reporting_context/material_facts/2',
   prior:'Revenue increased.',new:'Revenue grew year over year despite seasonal sequential declines.',
   rationale:'Distinguish comparison bases.',verification_outcome:'accepted',
   gap:{detail:'Unsupported immaterial detail removed.',modeling_impact:'Remaining evidence independently sufficient.'}}}];
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.equal(b.host.querySelector('.wr-outcome'),null);
 b.button('Details and files for Evidence correction').click();
 const text=b.doc.body.textContent;
 assert.match(text,/VF01 at \/reporting_context\/material_facts\/2/);
 assert.match(text,/Original: Revenue increased/);assert.match(text,/seasonal sequential declines/);
 assert.match(text,/Independent verification: accepted/);assert.match(text,/Research gap:/);
 b.renderer.clear();
});

test('prepared replacement shows awaiting start without counting its journal age as runtime',()=>{
 const b=browser(async()=>new Response('{}'));
 const prepared={...run('new'),execution_status:'prepared',execution_started_at:null,
  execution_elapsed_seconds:0,elapsed_seconds:660,replaces_run_id:'old'};
 prepared.workflow.nodes=[{id:'admin',kind:'coordinator',label:'Replacement prepared',status:'completed',artifacts:[]},
  {id:'a',kind:'agent',label:'Evidence assembler',status:'pending',attempt:0,artifacts:[]}];
 b.renderer.render(prepared,{mode:'company',runs:[prepared]});
 assert.equal(b.host.querySelector('.wr-outcome'),null);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Execution runtime: Not started/);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Total elapsed time: 00h 11m 00s/);
 assert.match(b.host.querySelector('.wr-summary').textContent,/0 running/);
 const selector=b.host.querySelectorAll('select').find(s=>s.getAttribute('aria-label')==='Review run');
 assert.match(selector.textContent,/Prepared – awaiting start/);b.renderer.clear();
});

test('execution runtime uses recorded start while legacy duration remains available',()=>{
 const b=browser(async()=>new Response('{}'));
 const started={...run(),execution_status:'running',execution_started_at:1200,
  execution_elapsed_seconds:30,elapsed_seconds:230};
 b.renderer.render(started,{mode:'company'});
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Execution runtime: 00h 00m 30s/);
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Total elapsed time: 00h 03m 50s/);
 b.renderer.render({...started,execution_elapsed_seconds:null},{mode:'company'});
 assert.match(b.host.querySelector('.wr-runtime').textContent,/Unavailable/);b.renderer.clear();
});

test('pending replacement reconciliation remains reachable after reload on new or abandoned review',()=>{
 for(const status of ['running','cancelled']) {
  const b=browser(async()=>new Response('{}'));let opened,closed=0;
  b.win.ReviewReplacement={pendingRequests:(win,symbol)=>{assert.equal(symbol,'MU');return [{run_id:'old'}];},
   open:(win,old)=>{opened=old;return {close:()=>closed++};},promptFor:()=>''};
  const current=run(status==='running'?'new':'old');current.status=status;
  b.renderer.render(current,{mode:'company'});
  const check=b.button('Check pending replacement');assert(check);check.click();
  assert.equal(opened.id,'old');assert.equal(opened.symbol,'MU');
  if(status==='cancelled')assert.equal(b.button('Abandon and start new review'),undefined);
  b.renderer.clear();assert.equal(closed,1);
 }
});

test('inspector separates observed execution intervals from unknown readings',()=>{
 const b=browser(async()=>new Response('{}'));const current=run();
 current.workflow.nodes[0].execution_timings={ready_to_dispatch:{status:'recorded',seconds:3},
  observed_host_span:{status:'not_recorded',seconds:null},host_finish_to_archive:{status:'clock_inconsistent',seconds:null}};
 current.workflow.nodes[0].execution_measurements={dispatch_requested:{occurred_at:1003,observed_at:1005,source:'host_receipt',artifacts:[]}};
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const dialog=b.doc.body.querySelector('dialog');assert.match(dialog.textContent,/Execution measurements/);
 assert.match(dialog.textContent,/Ready to dispatch: 00h 00m 03s/);assert.match(dialog.textContent,/Observed host span: Not recorded/);
 assert.match(dialog.textContent,/Clock inconsistent/);assert.match(dialog.textContent,/host_receipt/);
 assert.match(dialog.textContent,/File availability and handoffs do not prove agent reading/);b.renderer.clear();
});

test('validation inspector reports overlap-aware time and missing phase coverage',()=>{
 const b=browser(async()=>new Response('{}'));const current=run();
 Object.assign(current.workflow.nodes[0],{origin:'stage',stage:'scenario_validation'});
 current.workflow.execution_baseline={through_validation_seconds:90,covered_stage_seconds:79,
  outside_stage_seconds:11,groups:{scenarios:{start_spread_seconds:13}},
  primary_authors:{bound_host_spans:0,expected:11},
  validation_phases:{payload_preparation:{seconds:null,measured_completions:0,attempts:0},
   economic_challenge:{seconds:41,measured_completions:1,attempts:1},
   final_dry_run:{seconds:0,measured_completions:1,attempts:1}}};
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const text=b.doc.body.querySelector('dialog').textContent;
 assert.match(text,/First stage through validation: 00h 01m 30s/);
 assert.match(text,/Outside recorded stages: 00h 00m 11s/);
 assert.match(text,/Payload preparation: Unknown/);
 assert.match(text,/Independent economic challenge: 00h 00m 41s/);
 assert.match(text,/Final dry run: 00h 00m 00s/);
 assert.match(text,/Receipt-backed host spans for primary authors: 0 of 11/);
 b.renderer.clear();
});

test('legacy inspector does not fabricate execution measurements',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'company',versionId:1});
 b.button('Details and files for Author').click();
 assert.match(b.doc.body.querySelector('dialog').textContent,/Execution milestones were not recorded/);b.renderer.clear();
});

test('waiting reservation and analytical execution budget are distinct',()=>{
 const b=browser(async()=>new Response('{}'));const current=run();
 Object.assign(current.workflow.nodes[0],{status:'reserved',attempt:3,execution_attempts:1,reservation:{phase:'reserved'}});
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const text=b.doc.body.querySelector('dialog').textContent;
 assert.match(text,/Reservation reserved/);assert.match(text,/Analytical executions committed: 1\/2/);b.renderer.clear();
});

test('durable inspector shows failure separately and checks current missing companions on demand',async()=>{
 const identity={run_id:'run',symbol:'MU',stage:'evidence_assembler',attempt:1,lease_id:'LEASE',agent_id:'author',input_hash:'a'.repeat(64),methodology_hashes:{method:'b'.repeat(64)}};
 const calls=[];const b=browser(async url=>{calls.push(url);return new Response(JSON.stringify(url.endsWith('/recovery')?
  {recovery:{stages:{evidence_assembler:{binding:identity,output_state:'files_preserved',analytical_gate:'blocked',next_action:'recover_missing_originals',missing_files:['source-receipts.json'],invalid_files:[]}},activities:{}}}:{}));});
 const current=run();Object.assign(current.workflow.nodes[0],{stage:'evidence_assembler',origin:'stage',
  output_contract:{binding:identity},failure:{kind:'infrastructure_interruption',reason:'Transport disconnected',last_progress_at:100,elapsed_seconds:80}});
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const dialog=b.doc.body.querySelector('dialog');assert.match(dialog.textContent,/infrastructure interruption/);
 dialog.querySelectorAll('button').find(n=>n.textContent==='Check durable recovery').click();await settle();await settle();
 assert.match(dialog.textContent,/files preserved/);assert.match(dialog.textContent,/source-receipts.json/);
 assert.match(dialog.textContent,/Analytical gate: blocked/);assert.equal(calls.filter(u=>u.endsWith('/recovery')).length,1);
 b.renderer.clear();
});

test('historical inspector never substitutes current attempt recovery state',async()=>{
 const calls=[];const b=browser(async url=>{calls.push(url);return new Response(JSON.stringify({recovery:{stages:{evidence_assembler:{
  output_state:'bundle_verified',analytical_gate:'completed',next_action:'retain_completed',missing_files:[],invalid_files:[],binding:{lease_id:'NEW'}}},activities:{}}}));});
 const current=run();Object.assign(current.workflow.nodes[0],{id:'stage:evidence_assembler:OLD',stage:'evidence_assembler',origin:'stage',
  historical:true,lease_id:'OLD',status:'failed',output_contract:{binding:{lease_id:'OLD'}}});
 b.renderer.render(current,{mode:'company',versionId:1});
 b.button('Show previous attempts').click();b.button('Details and files for Author').click();
 const dialog=b.doc.body.querySelector('dialog');
 const check=dialog.querySelectorAll('button').find(n=>n.textContent==='Check durable recovery');
 if(check){check.click();await settle();await settle();}
 assert.match(dialog.textContent,/Historical invocation/);
 assert.doesNotMatch(dialog.textContent,/Analytical gate: completed/);
 assert.equal(calls.filter(u=>u.endsWith('/recovery')).length,0);b.renderer.clear();
});

test('legacy validation checkpoint exposes an integrity check without claiming a tracked bundle or new author',async()=>{
 const identity={run_id:'run',symbol:'TEST',stage:'evidence_assembler',attempt:1,lease_id:'OLD',agent_id:'original-author',input_hash:'a'.repeat(64),methodology_hashes:{method:'b'.repeat(64)}};
 const b=browser(async()=>new Response(JSON.stringify({recovery:{stages:{evidence_assembler:{
  binding:identity,output_state:'legacy_originals_verified',analytical_gate:'running',next_action:'resume_validation_only',missing_files:[],invalid_files:[]}},activities:{}}})));
 const current=run();Object.assign(current.workflow.nodes[0],{stage:'evidence_assembler',origin:'stage',
  lease_id:'OLD',legacy_output_recovery:{binding:identity,at:100}});
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const dialog=b.doc.body.querySelector('dialog');
 const check=dialog.querySelectorAll('button').find(n=>n.textContent==='Check durable recovery');
 assert(check,'Legacy originals must have a current integrity check');check.click();await settle();await settle();
 assert.match(dialog.textContent,/Legacy originals reconciled/);assert.match(dialog.textContent,/legacy originals verified/);
 assert.match(dialog.textContent,/resume validation only/);assert.doesNotMatch(dialog.textContent,/Complete bundle verified/);
 b.renderer.clear();
});

test('current inspector rejects a recovery response for a superseding lease',async()=>{
 const b=browser(async url=>new Response(JSON.stringify(url.endsWith('/recovery')?{recovery:{stages:{evidence_assembler:{
  output_state:'bundle_verified',analytical_gate:'completed',next_action:'retain_completed',missing_files:[],invalid_files:[],binding:{lease_id:'NEW'}}},activities:{}}}:{})));
 const current=run();Object.assign(current.workflow.nodes[0],{stage:'evidence_assembler',origin:'stage',lease_id:'OLD',output_contract:{binding:{lease_id:'OLD'}}});
 b.renderer.render(current,{mode:'company',versionId:1});b.button('Details and files for Author').click();
 const dialog=b.doc.body.querySelector('dialog');dialog.querySelectorAll('button').find(n=>n.textContent==='Check durable recovery').click();await settle();await settle();
 assert.match(dialog.textContent,/different invocation/);assert.doesNotMatch(dialog.textContent,/Analytical gate: completed/);b.renderer.clear();
});

test('company selector exposes unsaved challenge outcomes without calling them saved provenance',()=>{
 const changes=[];const b=browser(async()=>new Response('{}'),(...args)=>changes.push(args));
 const challenge={...run('challenge'),review_kind:'challenge',status:'completed',review_outcome:'awaiting_approval',elapsed_seconds:90};
 b.renderer.render(challenge,{mode:'company',versionId:1,selectedRunId:null,runs:[challenge,{...run('old'),status:'cancelled'}]});
 assert.match(b.host.textContent,/Awaiting approval/);assert.match(b.host.textContent,/1m 30s/);
 const selector=b.host.querySelectorAll('select').find(s=>s.getAttribute('aria-label')==='Review run');
 assert(selector);selector.value='old';selector.dispatch('change');assert.deepEqual(changes,[['company','old']]);
 b.renderer.clear();
});

test('refresh preserves the pinned historical review',()=>{
 const changes=[];const b=browser(async()=>new Response('{}'),(...args)=>changes.push(args));
 b.renderer.render(run('old'),{mode:'company',versionId:1,selectedRunId:'old',runs:[run('old')]});
 b.button('Refresh').click();assert.deepEqual(changes,[['company','old']]);b.renderer.clear();
});

test('cancelled challenge status takes precedence over its earlier continuation decision',()=>{
 const b=browser(async()=>new Response('{}'));
 const cancelled={...run('cancelled'),review_kind:'challenge',status:'cancelled',review_outcome:'re_evaluation_required'};
 b.renderer.render(cancelled,{mode:'company',versionId:1,selectedRunId:null,runs:[cancelled]});
 assert.equal(b.host.querySelector('.wr-outcome'),null);
 const selector=b.host.querySelectorAll('select').find(s=>s.getAttribute('aria-label')==='Review run');
 assert.match(selector.textContent,/cancelled/i);assert.doesNotMatch(b.host.textContent,/Re-evaluation in progress/);
 b.renderer.clear();
});
test('real renderer toggles kinds and Escape exits expanded mode after toolbar focus changes',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 assert.match(b.host.textContent,/Author/);assert.match(b.host.textContent,/System step/);
 b.button('Hide coordinator & system steps').click();
 assert.equal(b.host.querySelectorAll('.wr-node').length,1);
 b.button('Expand graph').click();assert.match(b.host.className,/wr-expanded/);
 b.doc.dispatch('keydown',{key:'Escape'});assert.doesNotMatch(b.host.className,/wr-expanded/);
 b.renderer.clear();
});

function pointer(viewport,name,extra={}) {
 const event={target:viewport,pointerId:1,isPrimary:true,pointerType:'mouse',button:0,buttons:1,clientX:200,clientY:180,
  prevented:false,stopped:false,preventDefault(){this.prevented=true;},stopImmediatePropagation(){this.stopped=true;},...extra};
 viewport.dispatch(name,event);return event;
}
test('dragging a card pans both axes, captures the pointer and suppresses only the drag click',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 const viewport=b.host.querySelector('.wr-viewport'),card=b.host.querySelector('.wr-node');
 viewport.scrollLeft=120;viewport.scrollTop=250;
 assert.equal(pointer(viewport,'pointerdown',{target:card}).prevented,true);
 assert.equal(viewport.captured,1);
 pointer(viewport,'pointermove',{clientX:198,clientY:179});
 assert.equal(viewport.scrollTop,250);assert.doesNotMatch(viewport.className,/wr-panning/);
 pointer(viewport,'pointermove',{clientX:150,clientY:100});
 assert.equal(viewport.scrollLeft,170);assert.equal(viewport.scrollTop,330);assert.match(viewport.className,/wr-panning/);
 pointer(viewport,'pointerup');assert.equal(viewport.captured,null);assert.doesNotMatch(viewport.className,/wr-panning/);
 assert.equal(pointer(viewport,'click').stopped,true);assert.equal(pointer(viewport,'click').stopped,false);
 b.renderer.clear();
});
test('info buttons, arrow controls, native touch, secondary buttons and scrollbar gutters do not start a drag',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 const viewport=b.host.querySelector('.wr-viewport'),info=b.button('Details and files for Author');
 const arrow=b.doc.createElementNS('http://www.w3.org/2000/svg','path');arrow.setAttribute('role','button');
 for(const extra of [{target:info},{target:arrow},{pointerType:'touch'},{button:2},{isPrimary:false},
  {clientX:601},{clientY:401},{clientX:0},{clientY:0}]) {
  assert.equal(pointer(viewport,'pointerdown',extra).prevented,false);assert.equal(viewport.captured,null);
 }
 b.renderer.clear();
});
test('cancellation, capture loss and released buttons end dragging; unrelated pointers cannot move it',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 const viewport=b.host.querySelector('.wr-viewport');
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{pointerId:2,clientY:100});
 assert.equal(viewport.scrollTop,0);pointer(viewport,'pointerup',{pointerId:2});assert.equal(viewport.captured,1);
 pointer(viewport,'pointermove',{clientY:100});pointer(viewport,'pointercancel');
 assert.equal(viewport.captured,null);assert.doesNotMatch(viewport.className,/wr-panning/);
 assert.equal(pointer(viewport,'click').stopped,false);
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:90});
 viewport.releasePointerCapture(1);assert.doesNotMatch(viewport.className,/wr-panning/);
 const top=viewport.scrollTop;pointer(viewport,'pointermove',{clientY:20});assert.equal(viewport.scrollTop,top);
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{buttons:0});assert.equal(viewport.captured,null);
 b.renderer.clear();
});
test('a later pointerdown on a control still allows its click after a drag with no click event',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 const viewport=b.host.querySelector('.wr-viewport'),info=b.button('Details and files for Author');
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:100});pointer(viewport,'pointerup');
 pointer(viewport,'pointerdown',{target:info});assert.equal(pointer(viewport,'click',{target:info}).stopped,false);
 b.renderer.clear();
});
test('refresh, expansion and filters preserve both axes; review, mode and version changes reset them',()=>{
 const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
 b.renderer.render(current,context);
 const setPosition=()=>{const v=b.host.querySelector('.wr-viewport');v.scrollLeft=80;v.scrollTop=240;};
 const position=()=>{const v=b.host.querySelector('.wr-viewport');return [v.scrollLeft,v.scrollTop];};
 setPosition();b.renderer.render(current,context);assert.deepEqual(position(),[80,240]);
 b.button('Expand graph').click();assert.deepEqual(position(),[80,240]);
 b.button('Hide coordinator & system steps').click();assert.deepEqual(position(),[80,240]);
 b.renderer.render(run('different'),context);assert.deepEqual(position(),[0,0]);
 setPosition();b.renderer.render(run('different'),{mode:'viewed',versionId:1});assert.deepEqual(position(),[0,0]);
 setPosition();b.renderer.render(run('different'),{mode:'viewed',versionId:2});assert.deepEqual(position(),[0,0]);
 b.renderer.clear();
});
test('navigation and clear release a captured drag before removing its viewport',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 let viewport=b.host.querySelector('.wr-viewport');pointer(viewport,'pointerdown');
 b.renderer.render(run('different'),{mode:'active',versionId:1});assert.equal(viewport.captured,null);
 viewport=b.host.querySelector('.wr-viewport');pointer(viewport,'pointerdown');
 b.renderer.clear();assert.equal(viewport.captured,null);assert.equal(b.host.children.length,0);
});
const flushRender=()=>new Promise(resolve=>setTimeout(resolve,0));
test('META revision87 separates waiting coordinator, completed task, reserved verifier and analytical Lead',()=>{
 const {execFileSync}=require('node:child_process');
 const record=JSON.parse(execFileSync(process.env.PYTHON || 'python3',['tests/fixtures/project_meta_review.py','87'],{encoding:'utf8'}));
 const b=browser(async()=>new Response('{}'));b.renderer.render(record,{mode:'company',runs:[record]});
 assert.equal(b.host.querySelector('.wr-coordinator-status').textContent,'Waiting');
 assert.match(b.host.querySelector('.wr-coordinator-latest').textContent,/Evidence verifier: output contract registered.*Revision 87/);
 assert.match(b.host.querySelector('.wr-coordinator-summary').textContent,/Reserved analytical work: Evidence verifier/);
 const tasks=b.host.querySelectorAll('.wr-coordinator-task');
 assert(tasks.some(n=>n.textContent.includes('Abandonment verified; Dutch replacement prepared')&&n.textContent.includes('Completed')));
 assert(tasks.every(n=>n.querySelector('.wr-kind').textContent==='Coordinator task'));
 assert(b.host.querySelectorAll('.wr-node').some(n=>n.textContent.includes('Evidence verifier')&&n.querySelector('.wr-status').textContent==='Reserved'));
 assert(b.host.querySelectorAll('.wr-analytical-review').some(n=>n.querySelector('.wr-kind').textContent==='Analytical Lead review'));
 const edges=record.workflow.edges.length;
 b.button('Collapse coordinator tasks').click();assert.match(b.host.querySelector('.wr-graph').className,/wr-tasks-collapsed/);
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,tasks.length);
 assert.equal(record.workflow.edges.length,edges);
 b.button('Expand coordinator tasks').click();assert.doesNotMatch(b.host.querySelector('.wr-graph').className,/wr-tasks-collapsed/);
 b.renderer.clear();
});

for(const [state,label] of [['active','Active - recorded task'],['waiting','Waiting'],['interrupted','Interrupted - recorded infrastructure failure'],['completed','Completed']])
 test('coordinator summary renders recorded '+state+' independently of completed tasks',()=>{
  const b=browser(async()=>new Response('{}')),record=run();
  record.workflow.coordinator={status:state,label,reason:'Recorded fixture state',as_of_revision:7,task_count:1,historical_task_count:0};
  record.workflow.nodes.push({id:'task',kind:'coordinator',origin:'activity',label:'Prepare inputs',status:'completed',started_at:1,elapsed_seconds:30,artifacts:[]});
  b.renderer.render(record,{mode:'company'});assert.equal(b.host.querySelector('.wr-coordinator-status').textContent,label);
  assert.equal(b.host.querySelector('.wr-coordinator-task').querySelector('.wr-status').textContent,'Completed');
  b.button('Coordinator status details').click();assert.match(b.doc.body.querySelector('dialog').textContent,/Recorded fixture state/);
  b.renderer.clear();
 });

test('legacy historical graph never infers coordinator liveness or completion from review or task status',()=>{
 const b=browser(async()=>new Response('{}')),record=run();record.status='completed';
 record.version_view={historical:true,snapshot_available:true,saved_version_id:7};
 record.workflow.nodes.push({id:'old',kind:'coordinator',origin:'activity',label:'Old task',status:'completed',artifacts:[]});
 b.renderer.render(record,{mode:'viewed',versionId:7});
 assert.equal(b.host.querySelector('.wr-coordinator-status').textContent,'Status not recorded');
 assert.match(b.host.querySelector('.wr-coordinator-summary').textContent,/Historical coordinator status/);b.renderer.clear();
});

for(const desktop of [true,false])test(`${desktop?'Desktop':'Mobile'} reveals retired coordinator tasks beside the summary without changing recorded status`,async()=>{
 const pin={path:'task.md',sha256:'c'.repeat(64),bytes:20};
 const b=browser(async()=>new Response(JSON.stringify({evaluation:{symbol:'MU',run_id:'run',base_version_id:1,files:{'task.md':pin}}})),()=>{},true,{matches:desktop,addEventListener(){},removeEventListener(){}});
 const record=run();record.revision=115;
 record.workflow.coordinator={status:'waiting',label:'Waiting',reason:'No coordinator task is currently recorded as running.',
  task_count:0,historical_task_count:3,as_of_revision:115,latest_activity:{label:'Omission auditor: activation committed',at:10,revision:115}};
 record.workflow.nodes.push(
  {id:'old-task',kind:'coordinator',origin:'activity',label:'Full review coordination',status:'superseded',recorded_status:'running',historical:true,artifacts:[pin]},
  {id:'old-readiness',kind:'coordinator',origin:'activity',label:'Full review scope and readiness',status:'completed',historical:true,artifacts:[]},
  {id:'old-checkpoint',kind:'coordinator',origin:'activity',label:'Review checkpoint',status:'superseded',historical:true,artifacts:[]},
  {id:'old-author',kind:'agent',origin:'stage',label:'Previous evidence author',status:'completed',historical:true,artifacts:[]});
 const before=structuredClone(record),context={mode:'company'};
 b.renderer.render(record,context);
 assert.equal(b.host.querySelector('.wr-coordinator-task'),null);
 assert.match(b.host.querySelector('.wr-coordinator-summary').textContent,/0 current coordinator tasks/);
 assert.match(b.host.querySelector('.wr-coordinator-empty').textContent,/All recorded coordinator tasks belong to previous attempts/);
 assert.match(b.host.querySelector('.wr-coordinator-history').textContent,/hidden by the history filter/);
 assert.equal(b.button('Collapse coordinator tasks'),undefined,'No collapse control for absent cards');
 assert.equal(b.button('Show previous coordinator tasks').getAttribute('aria-pressed'),'false');
 b.button('Show previous coordinator tasks').click();
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3);
 assert(b.host.querySelectorAll('.wr-coordinator-task').every(n=>n.className.includes('wr-historical')&&n.textContent.includes('Previous')));
 assert.equal(b.host.querySelector('.wr-coordinator-status').textContent,'Waiting');
 assert.equal(b.host.querySelector('.wr-summary').textContent,'0 running · 1 completed · 1 pending');
 assert(!b.host.textContent.includes('Previous evidence author'));
 b.button('Collapse coordinator tasks').click();
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3);
 b.button('Details and files for Full review coordination').click();await settle();
 assert.match(b.doc.body.querySelector('dialog').textContent,/Superseded/);
 assert(b.doc.body.querySelector('dialog').querySelectorAll('a').some(n=>n.textContent==='Download original'));
 b.doc.body.querySelector('dialog').querySelectorAll('button').find(n=>n.textContent==='Close').click();await settle();
 b.renderer.render({...record,revision:116},context);
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3,'Polling preserves the visibility choice');
 b.button('Hide previous coordinator tasks').click();
 assert.equal(b.host.querySelector('.wr-coordinator-task'),null);
 b.button('Show previous attempts').click();
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3);
 assert(b.host.textContent.includes('Previous evidence author'));
 assert.equal(b.button('Hide previous coordinator tasks'),undefined,'Global history is controlled by its own toggle');
 b.button('Hide previous attempts').click();
 assert.equal(b.host.querySelector('.wr-coordinator-task'),null);
 b.button('Show previous coordinator tasks').click();
 b.button('Show previous attempts').click();b.button('Hide previous attempts').click();
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3,'Global history preserves the coordinator-only preference');
 assert(!b.host.textContent.includes('Previous evidence author'));
 b.button('Hide coordinator & system steps').click();
 assert.equal(b.host.querySelector('.wr-coordinator-task'),null);
 b.button('Show coordinator & system steps').click();
 assert.equal(b.host.querySelectorAll('.wr-coordinator-task').length,3);
 assert.deepEqual(record,before);b.renderer.clear();
});

test('a view without coordinator task records explains the gap without offering empty controls',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'company'});
 assert.match(b.host.querySelector('.wr-coordinator-empty').textContent,/No coordinator task cards are recorded/);
 assert.equal(b.button('Collapse coordinator tasks'),undefined);
 assert.equal(b.button('Show previous coordinator tasks'),undefined);
 assert.equal(b.host.querySelector('.wr-coordinator-status').textContent,'Status not recorded');b.renderer.clear();
});

test('collapsed task lane preserves exact handoffs, artifacts, analytical Lead and previous attempts',async()=>{
 const pin={path:'task.md',sha256:'c'.repeat(64),bytes:20};
 const b=browser(async()=>new Response(JSON.stringify({evaluation:{symbol:'MU',run_id:'run',base_version_id:1,files:{'task.md':pin}}})),()=>{},true);
 const record=run();record.workflow={nodes:[
  {id:'a',kind:'agent',origin:'stage',label:'Evidence author',status:'completed',artifacts:[pin]},
  {id:'task',kind:'coordinator',origin:'activity',label:'Prepare complete verifier inputs',status:'completed',started_at:10,elapsed_seconds:50,artifacts:[pin],inputs:[{node_id:'a',artifacts:[pin]}]},
  {id:'lead',kind:'coordinator',origin:'stage',stage:'lead',label:'Lead',status:'pending',artifacts:[]},
  {id:'old',kind:'coordinator',origin:'activity',label:'Previous preparation',status:'superseded',recorded_status:'running',historical:true,artifacts:[]}
 ],edges:[{source:'a',target:'task',kind:'handoff',artifacts:[pin]},{source:'task',target:'lead',kind:'dependency',artifacts:[]}]};
 b.renderer.render(record,{mode:'company'});
 const connections=()=>b.host.querySelector('svg').querySelectorAll('path').filter(n=>n.getAttribute('marker-end'));
 assert.deepEqual(connections().map(n=>n.dataset.kind),['handoff','dependency']);
 b.button('Collapse coordinator tasks').click();
 assert.deepEqual(connections().map(n=>n.dataset.kind),['handoff','dependency']);
 const task=b.host.querySelector('.wr-coordinator-task');assert.match(task.textContent,/00h 00m 50s.*1 files/);
 b.button('Details and files for Prepare complete verifier inputs').click();await settle();
 assert.match(b.doc.body.querySelector('dialog').textContent,/Coordinator task.*Completed.*00h 00m 50s/);
 assert(b.doc.body.querySelector('dialog').querySelectorAll('a').some(n=>n.textContent==='Download original'));
 b.button('Show previous attempts').click();assert.match(b.host.textContent,/Previous preparation/);
 b.button('Hide coordinator & system steps').click();assert.equal(b.host.querySelector('.wr-coordinator-summary'),null);
 assert(b.host.querySelector('.wr-analytical-review'),'Analytical Lead stays visible');
 assert.deepEqual(connections().map(n=>n.dataset.kind),['dependency']);
 b.renderer.clear();
});

test('progress refreshes preserve a held drag and apply only the latest update after its click',async()=>{
 const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
 b.renderer.render(current,context);const viewport=b.host.querySelector('.wr-viewport');
 pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientX:150,clientY:100});
 const updated=label=>({...current,workflow:{...current.workflow,nodes:current.workflow.nodes.map((n,i)=>i===0?{...n,label}:n)}});
 b.renderer.render(updated('Intermediate update'),context);b.renderer.render(updated('Latest update'),context);
 assert.equal(b.host.querySelector('.wr-viewport'),viewport);assert.equal(viewport.captured,1);
 assert.doesNotMatch(b.host.textContent,/update/);
 pointer(viewport,'pointermove',{clientX:100,clientY:20});
 assert.equal(viewport.scrollTop,160);assert.equal(viewport.scrollLeft,100);
 pointer(viewport,'pointerup');assert.equal(viewport.captured,null);
 assert.equal(b.host.querySelector('.wr-viewport'),viewport,'keep the old viewport through the pointer click');
 assert.equal(pointer(viewport,'click').stopped,true);
 await flushRender();const refreshed=b.host.querySelector('.wr-viewport');
 assert.notEqual(refreshed,viewport);assert.equal(refreshed.scrollTop,160);assert.equal(refreshed.scrollLeft,100);
 assert.equal(b.doc.activeElement,refreshed,'keep keyboard scrolling focused on the graph after applying progress');
 assert.match(b.host.textContent,/Latest update/);assert.doesNotMatch(b.host.textContent,/Intermediate update/);
 b.renderer.clear();
});
test('cancel, lost capture and released buttons flush deferred progress without leaving a stuck drag',async()=>{
 for(const end of ['pointercancel','lostpointercapture','buttons']) {
  const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
  b.renderer.render(current,context);const viewport=b.host.querySelector('.wr-viewport');
  pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:100});
  b.renderer.render({...current,status:'completed'},context);
  if(end==='lostpointercapture') viewport.releasePointerCapture(1);
  else pointer(viewport,end==='buttons'?'pointermove':end,{buttons:0});
  assert.equal(viewport.captured,null);assert.doesNotMatch(viewport.className,/wr-panning/);
  await flushRender();assert.notEqual(b.host.querySelector('.wr-viewport'),viewport);
  assert.equal(b.host.querySelector('.wr-viewport').scrollTop,80);
  b.renderer.clear();
 }
});
test('navigation discards pending progress immediately, even for the same run in another mode or version',async()=>{
 for(const next of [{run:run('different'),context:{mode:'active',versionId:1}},
  {run:run(),context:{mode:'viewed',versionId:1}},{run:run(),context:{mode:'active',versionId:2}}]) {
  const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
  b.renderer.render(current,context);const viewport=b.host.querySelector('.wr-viewport');
  pointer(viewport,'pointerdown');pointer(viewport,'pointermove',{clientY:100});
  const stale={...current,workflow:{nodes:[{...current.workflow.nodes[0],label:'Stale update'}],edges:[]}};
  b.renderer.render(stale,context);b.renderer.render(next.run,next.context);
  const replacement=b.host.querySelector('.wr-viewport');
  assert.equal(viewport.captured,null);assert.notEqual(replacement,viewport);assert.equal(replacement.scrollTop,0);
  await flushRender();assert.equal(b.host.querySelector('.wr-viewport'),replacement);
  assert.doesNotMatch(b.host.textContent,/Stale update/);b.renderer.clear();
 }
});
test('clear discards deferred updates and scheduled renders without resurrecting the graph',async()=>{
 for(const release of [false,true]) {
  const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
  b.renderer.render(current,context);const viewport=b.host.querySelector('.wr-viewport');
  pointer(viewport,'pointerdown');b.renderer.render({...current,status:'completed'},context);
  if(release) pointer(viewport,'pointerup');
  b.renderer.clear();assert.equal(viewport.captured,null);
  await flushRender();assert.equal(b.host.children.length,0);
 }
});
test('a newer refresh after release supersedes the queued render',async()=>{
 const b=browser(async()=>new Response('{}'));const current=run(),context={mode:'active',versionId:1};
 b.renderer.render(current,context);const viewport=b.host.querySelector('.wr-viewport');pointer(viewport,'pointerdown');
 b.renderer.render({...current,workflow:{nodes:[{...current.workflow.nodes[0],label:'Stale update'}],edges:[]}},context);
 pointer(viewport,'pointerup');b.renderer.render(current,context);
 const replacement=b.host.querySelector('.wr-viewport');
 await flushRender();assert.equal(b.host.querySelector('.wr-viewport'),replacement);assert.doesNotMatch(b.host.textContent,/Stale update/);
 b.renderer.clear();
});
test('a late close event from an old inspector cannot abort the next inspector',async()=>{
 const requests=[];const b=browser((url,options)=>new Promise(resolve=>requests.push({url,options,resolve})));
 b.renderer.render(run(),{mode:'active',versionId:1});
 b.button('Details and files for Author').click();
 b.button('Details and files for Save').click();await settle();
 assert.equal(requests.length,2);assert.equal(requests[0].options.signal.aborted,true);
 assert.equal(requests[1].options.signal.aborted,false);
 const response=()=>new Response(JSON.stringify({evaluation:{symbol:'MU',run_id:'run',base_version_id:1,files:{}}}));
 requests[1].resolve(response());requests[0].resolve(response());await settle();
 assert.match(b.doc.body.querySelector('dialog').textContent,/Select a file/);
 b.renderer.clear();await settle();
});
test('navigation closes a file inspector and ignores its late manifest',async()=>{
 let finish;const b=browser(()=>new Promise(resolve=>finish=resolve));
 b.renderer.render(run(),{mode:'active',versionId:1});b.button('Details and files for Author').click();
 b.renderer.render(run('different'),{mode:'active',versionId:1});
 finish(new Response(JSON.stringify({evaluation:{symbol:'MU',run_id:'run',base_version_id:1,files:{}}})));await settle();
 assert.equal(b.doc.body.querySelector('dialog'),null);assert.match(b.host.textContent,/different/);
 b.renderer.clear();
});
test('historical receipt view discloses missing graph instead of showing restarted agents',()=>{
 const b=browser(async()=>new Response('{}'));const historical=run();
 historical.status='historical';historical.stages.save={saved_version_id:7,status:'completed'};
 historical.version_view={historical:true,saved_version_id:7,snapshot_available:false};
 historical.workflow={nodes:[{id:'original-save',kind:'system',label:'Save',status:'completed',artifacts:[]}],edges:[]};
 b.renderer.render(historical,{mode:'viewed',versionId:7});
 assert.match(b.host.querySelector('.wr-version-context').textContent,/retained save receipt/i);
 assert.equal(b.host.querySelectorAll('.wr-node').length,1);
 assert.doesNotMatch(b.host.textContent,/No recorded review produced/);
 b.renderer.clear();
});

test('cancelled unstarted phase inspector shows unmeasured duration while a measured zero stays zero',()=>{
 const b=browser(async()=>new Response('{}'));const current=run();
 current.workflow.nodes=[
  {id:'queued',kind:'system',label:'Queued dry run',status:'cancelled',phase:'final_dry_run',
   finished_at:1200,elapsed_seconds:null,artifacts:[]},
  {id:'instant',kind:'system',label:'Immediate check',status:'completed',started_at:1200,
   finished_at:1200,elapsed_seconds:0,artifacts:[]}
 ];
 b.renderer.render(current,{mode:'active',versionId:1});
 b.button('Details and files for Queued dry run').click();
 const openDialog=()=>b.doc.body.querySelectorAll('dialog').find(n=>n.open);
 assert.match(openDialog().querySelector('p').textContent,/Unavailable/);
 assert.doesNotMatch(openDialog().querySelector('p').textContent,/0s$/);
 b.button('Details and files for Immediate check').click();
 assert.match(openDialog().querySelector('p').textContent,/00h 00m 00s$/);
 b.renderer.clear();
});

test('sealed returned author is waiting for validation instead of showing stale activation text',()=>{
 const b=browser(async()=>new Response('{}')),record=run();
 Object.assign(record.workflow.nodes[0],{status:'running',health:'blocked',
   presentation_status:'awaiting_validation',message:'Waiting for host acknowledgement'});
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.match(b.host.textContent,/Returned - awaiting validation/);
 assert.doesNotMatch(b.host.textContent,/no recent progress/);
 b.button('Details and files for Author').click();
 const details=b.doc.body.querySelector('dialog').textContent;
 assert.match(details,/Coordinator validation is pending/);
 assert.doesNotMatch(details,/Waiting for host acknowledgement/);
 assert.match(b.host.textContent,/0 running/);
 assert.match(b.host.textContent,/1 awaiting validation/);
});

test('finished subscription returns and blocked authors are excluded from live counts',()=>{
 const b=browser(async()=>new Response('{}')),record=run(),author=record.workflow.nodes[0];
 Object.assign(author,{status:'running',health:'blocked',presentation_status:'awaiting_reconciliation',
   message:'Waiting for host acknowledgement',reservation:{phase:'activated',activation:{id:'sub-'+'b'.repeat(64)}}});
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.match(b.host.textContent,/0 running.*1 awaiting reconciliation/);
 b.button('Details and files for Author').click();
 const details=b.doc.body.querySelector('dialog').textContent;
 assert.match(details,/Reconcile the original return/);
 assert.doesNotMatch(details,/Waiting for host acknowledgement/);
 Object.assign(author,{status:'blocked',presentation_status:'blocked',message:'HOLD - unreconciled cash'});
 const blocked=browser(async()=>new Response('{}'));
 blocked.renderer.render(record,{mode:'company',runs:[record]});
 assert.match(blocked.host.textContent,/0 running.*1 blocked/);
 assert.match(blocked.host.textContent,/Host timing unavailable/);
 blocked.button('Details and files for Author').click();
 assert.match(blocked.doc.body.querySelector('dialog').textContent,/unreconciled cash/);
});

test('subscription handoff cards separate unavailable timing from a recorded zero host span',()=>{
 const b=browser(async()=>new Response('{}')),record=run(),author=record.workflow.nodes[0];
 Object.assign(author,{status:'running',presentation_status:'awaiting_validation',elapsed_seconds:3600});
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.match(b.host.textContent,/Host timing unavailable/);
 Object.assign(author,{status:'completed',presentation_status:'completed',checkpoint:{},
   reservation:{activation:{id:'sub-'+'a'.repeat(64)}},execution_timings:{observed_host_span:{seconds:0}}});
 b.renderer.render(record,{mode:'company',runs:[record]});
 assert.match(b.host.textContent,/Host 00h 00m 00s/);
 assert.doesNotMatch(b.host.textContent,/Host timing unavailable/);
});

function validationRecord() {
 const record=run('validation-test'),stage='scenario_validation',parent='stage:'+stage+':attempt1';
 const pin={path:'model.json',sha256:'f'.repeat(64),bytes:12};
 record.presentation_label='Running';
 record.save_required=false;
 record.validation_phase_ids=['prep','audit'];
 record.validation_context={parent_id:parent,parent_progress_warning:true,
  active_phases:[{id:'audit',phase:'economic_challenge'}]};
 record.workflow.nodes=[
  {id:'a',kind:'agent',origin:'stage',stage:'scenario_a',label:'Author',status:'completed',artifacts:[pin]},
  {id:parent,stage,lease_id:'attempt1',kind:'coordinator',origin:'stage',label:'Scenario validation',
   started_at:100,elapsed_seconds:330,status:'running',presentation_status:'running_progress_warning'},
  {id:'prep',stage,origin:'activity',phase:'payload_preparation',label:'Collect original models',started_at:107,
   finished_at:226,elapsed_seconds:119,status:'completed',kind:'coordinator',artifacts:[pin]},
  {id:'audit',stage,origin:'activity',phase:'economic_challenge',label:'Review original economics',agent_id:'audit-owner',
   started_at:230,elapsed_seconds:200,status:'running',kind:'agent',inputs:[{node_id:'prep',artifacts:[pin]}]},
  ...['save','readback'].map(name=>({id:name,kind:'system',origin:'stage',stage:name,label:name.toUpperCase(),status:'pending'}))
 ];
 record.workflow.edges=[['a',parent],['prep',parent],['audit',parent],[parent,'save'],['save','readback']]
   .map(([source,target])=>({source,target,kind:'dependency',artifacts:[]}));
 record.workflow.edges.push({source:'a',target:'prep',kind:'handoff',artifacts:[pin]},
  {source:'prep',target:'audit',kind:'handoff',artifacts:[pin]});
 return record;
}

for(const desktop of [true,false])test('validation phases form one stage with real handoffs on '+(desktop?'desktop':'mobile'),async()=>{
 const b=browser(async()=>new Response('{}'),()=>{},true,{matches:desktop,addEventListener(){},removeEventListener(){}});
 const record=validationRecord(),original=structuredClone(record);
 b.renderer.render(record,{mode:'company'});
 const group=()=>b.host.querySelector('.wr-validation-group');
 assert(group());
 assert.deepEqual(group().querySelectorAll('.wr-node').map(c=>c.dataset.workflowCard),
  [record.validation_context.parent_id,'prep','audit']);
 assert.match(group().textContent,/Independent model audit/);
 assert.match(group().textContent,/00h 03m 20s/);
 assert.match(group().textContent,/Stage progress overdue/);
 assert.match(b.host.querySelector('.wr-summary').textContent,/1 running · 2 completed · 0 pending/);
 assert.doesNotMatch(b.host.textContent,/SAVE|READBACK/);
 assert.match(b.host.querySelector('.wr-lineage').textContent,/Read-only/);
 const arrows=()=>b.host.querySelectorAll('path').filter(p=>p.getAttribute('marker-end'));
 assert.equal(arrows().length,3,'Only the formal stage prerequisite and two actual file transfers');
 assert.equal(arrows().filter(p=>p.dataset.kind==='handoff').length,2);
 assert.equal(b.host.querySelector('.wr-with-coordinator'),null,'No empty coordinator row for nested tasks');
 b.button('Collapse phases').click();
 assert.equal(group().querySelectorAll('.wr-node').length,1);
 assert.match(group().textContent,/Independent model audit/);
 assert.match(group().textContent,/00h 03m 20s/);
 assert.match(b.host.querySelector('.wr-summary').textContent,/1 running/);
 assert.equal(arrows().length,1);
 b.renderer.render(record,{mode:'company'});
 assert(b.button('Expand phases'));
 b.button('Expand phases').click();
 b.button('Hide coordinator & system steps').click();
 assert.deepEqual(group().querySelectorAll('.wr-node').map(n=>n.dataset.workflowCard),[record.validation_context.parent_id,'audit']);
 assert.equal(arrows().filter(p=>p.dataset.kind==='handoff').length,0);
 b.button('Show coordinator & system steps').click();
 b.button('Details and files for Review original economics').click();
 const info=b.doc.body.querySelector('dialog');
 assert.match(info.textContent,/Review original economics/);
 assert.match(info.textContent,/audit-owner/);
 assert.deepEqual(record,original);
 b.renderer.clear();await settle();
});

test('completed dry-run activity does not close a blocked stage or suppress eligibility of save-capable steps',()=>{
 const b=browser(),r=validationRecord(),parent=r.workflow.nodes[1];
 delete r.validation_context;
 Object.assign(parent,{status:'blocked',presentation_status:'blocked',finished_at:510});
 Object.assign(r.workflow.nodes[3],{status:'completed',finished_at:431});
 r.workflow.nodes.push({id:'validate',stage:'scenario_validation',phase:'final_dry_run',kind:'system',
  origin:'activity',label:'Inspect proposal',started_at:440,finished_at:490,status:'completed',elapsed_seconds:50});
 r.workflow.edges.push({source:'validate',target:parent.id,kind:'dependency',artifacts:[]});
 r.validation_phase_ids.push('validate');
 r.workflow.nodes.push({...r.workflow.nodes[3],id:'archived',historical:true,label:'Previous auditor'});
 b.renderer.render(r,{mode:'company'});
 const group=()=>b.host.querySelector('.wr-validation-group');
 assert.match(group().textContent,/Blocked/);
 assert.match(group().textContent,/Final dry run/);
 assert.match(b.host.querySelector('.wr-summary').textContent,/0 running · 4 completed · 0 pending.*1 blocked/);
 b.button('Show previous attempts').click();
 assert.match(b.host.textContent,/Previous auditor/);
 assert.doesNotMatch(group().textContent,/Previous auditor/);
 r.save_required=true;b.renderer.render(r,{mode:'company'});
 assert.match(b.host.querySelector('.wr-summary').textContent,/2 pending/);
 assert.match(b.host.textContent,/SAVE/);
 b.renderer.clear();
});

test('unphased, retired and out-of-window activity stays separate without inferred timers',()=>{
 const b=browser(),r=validationRecord();delete r.validation_context;
 r.validation_phase_ids=[];
 r.workflow.nodes[2].started_at=90;
 delete r.workflow.nodes[3].phase;
 b.renderer.render(r,{mode:'viewed'});
 assert.equal(b.host.querySelector('.wr-validation-group'),null);
 assert.match(b.host.textContent,/Review original economics/);
 assert.match(b.host.textContent,/Collect original models/);
 assert.match(b.host.textContent,/Running – progress warning/);
 b.renderer.clear();
});

test('only server-bound phases group, and hiding their cards must not revive a parent warning',()=>{
 const b=browser(),r=validationRecord(),p=r.workflow.nodes[2];
 r.workflow.nodes.splice(3,1);
 r.validation_phase_ids=['prep'];
 r.validation_context.active_phases=[{id:'prep',phase:'payload_preparation'}];
 Object.assign(p,{status:'running',elapsed_seconds:41,finished_at:null});
 b.renderer.render(r,{mode:'company'});
 assert.match(b.host.querySelector('.wr-summary').textContent,/1 running/);
 b.button('Hide coordinator & system steps').click();
 assert.doesNotMatch(b.host.textContent,/Running – progress warning/);
 assert.match(b.host.textContent,/Stage progress overdue/);
 assert.match(b.host.textContent,/Prepare models and aggregate/);
 b.button('Show coordinator & system steps').click();
 delete r.validation_context;
 r.validation_phase_ids=[];
 b.renderer.render(r,{mode:'company'});
 assert.equal(b.host.querySelector('.wr-validation-group'),null);
 assert.match(b.host.querySelector('.wr-summary').textContent,/2 running/);
 delete r.validation_phase_ids;
 b.renderer.render(r,{mode:'company'});
 assert.equal(b.host.querySelector('.wr-validation-group'),null);
 b.renderer.clear();
});

test('phase summaries keep child warnings and parent detail distinct even in the collapsed group',async()=>{
 const b=browser(async()=>new Response('{}')),r=validationRecord();
 r.workflow.nodes[3].presentation_status='running_progress_warning';
 r.progress_warning_nodes=['audit'];
 r.presentation_label='Running – progress warning';
 b.renderer.render(r,{mode:'company'});
 b.button('Collapse phases').click();
 const group=b.host.querySelector('.wr-validation-group');
 assert.equal(group.querySelector('.wr-node').dataset.state,'warning');
 assert.match(group.textContent,/Independent model audit.*progress warning/);
 assert.match(group.textContent,/Stage progress overdue/);
 assert.equal(b.button('Collapse coordinator tasks'),undefined);
 b.button('Details and files for Scenario validation').click();
 const dialog=b.doc.body.querySelector('dialog');
 assert.match(dialog.textContent,/Independent model audit.*progress warning/);
 assert.match(dialog.textContent,/Stage progress overdue/);
 b.renderer.clear();await settle();
});

test('a separate intermediate task retains dependencies and does not restore the double count',()=>{
 const b=browser(undefined,undefined,true),r=validationRecord();
 r.workflow.nodes.push({id:'separate',kind:'agent',origin:'activity',label:'Independent check',status:'completed'});
 for(const [source,target] of [['prep','separate'],['separate','audit']])
  r.workflow.edges.push({source,target,kind:'dependency',artifacts:[]});
 b.renderer.render(r,{mode:'company'});
 assert.match(b.host.querySelector('.wr-summary').textContent,/1 running · 3 completed/);
 assert.match(b.host.textContent,/Independent check/);
 assert.match(b.host.textContent,/Stage progress overdue/);
 assert.doesNotMatch(b.host.textContent,/Running – progress warning/);
 assert.equal(b.host.querySelector('.wr-validation-group'),null);
 const validation=b.host.querySelectorAll('.wr-node').find(c=>c.dataset.workflowCard===r.validation_context.parent_id);
 b.host.querySelector('.wr-viewport').dispatch('click',{target:validation});
 assert.deepEqual(b.host.querySelectorAll('.wr-connected').map(path=>path.getAttribute('aria-label')).sort(),[
  'Workflow dependency from Author to Scenario validation',
  'Workflow dependency from Collect original models to Scenario validation',
  'Workflow dependency from Review original economics to Scenario validation'
 ]);
 b.renderer.clear();
});

test('hiding concurrent coordinator phases keeps their actual count and individual warnings',()=>{
 const b=browser(),r=validationRecord();
 Object.assign(r.workflow.nodes[2],{status:'running',finished_at:null,presentation_status:'running_progress_warning'});
 Object.assign(r.workflow.nodes[3],{phase:'final_dry_run',kind:'system'});
 r.validation_context.active_phases=[{id:'prep',phase:'payload_preparation'},{id:'audit',phase:'final_dry_run'}];
 r.progress_warning_nodes=['prep'];
 b.renderer.render(r,{mode:'company'});
 b.button('Hide coordinator & system steps').click();
 assert.match(b.host.querySelector('.wr-summary').textContent,/2 running/);
 assert.match(b.host.textContent,/Prepare models and aggregate.*progress warning/);
 b.renderer.clear();
});

test('a hidden preparation phase keeps the dependency from an external agent to validation',()=>{
 const b=browser(undefined,undefined,true),r=validationRecord();
 r.workflow.nodes.push({id:'outside',kind:'agent',origin:'activity',label:'Independent input',status:'completed'});
 r.workflow.edges.push({source:'outside',target:'prep',kind:'handoff',artifacts:r.workflow.nodes[0].artifacts});
 b.renderer.render(r,{mode:'company'});
 b.button('Collapse phases').click();
 const collapsed=b.host.querySelectorAll('path').filter(p=>p.getAttribute('aria-label')?.includes('from Independent input'));
 assert.deepEqual(collapsed.map(p=>p.getAttribute('aria-label')),['Workflow dependency from Independent input to Scenario validation']);
 b.button('Expand phases').click();
 assert(b.host.querySelectorAll('path').some(p=>p.dataset.kind==='handoff'&&
  p.getAttribute('aria-label')?.includes('from Independent input to Prepare models and aggregate')));
 b.button('Hide coordinator & system steps').click();
 const arrows=b.host.querySelectorAll('path').filter(p=>p.getAttribute('aria-label')?.includes('from Independent input'));
 assert(arrows.some(p=>p.getAttribute('aria-label')==='Workflow dependency from Independent input to Scenario validation'));
 assert(arrows.every(p=>p.dataset.kind==='dependency'));
 b.renderer.clear();
});

test('phase durations exclude holds and distinguish measured zero from missing running evidence',()=>{
 const b=browser(),r=validationRecord();
 r.workflow.nodes[2].phase_running_seconds=null;
 r.workflow.nodes[3].phase_running_seconds=2;
 b.renderer.render(r,{mode:'company'});
 const group=()=>b.host.querySelector('.wr-validation-group');
 assert.match(group().textContent,/Independent model audit · 00h 00m 02s/);
 assert.match(group().textContent,/Prepare models and aggregate.*Not recorded/);
 assert.doesNotMatch(group().textContent,/00h 03m 20s|00h 01m 59s/);
 r.workflow.nodes[3].phase_running_seconds=0;
 b.renderer.render(r,{mode:'company'});
 assert.match(group().textContent,/Independent model audit · 00h 00m 00s/);
 b.renderer.clear();
});

test('a closed review shows one last recorded task without claiming live work or host termination',()=>{
 const b=browser(),r=validationRecord();
 r.status='cancelled';r.presentation_label='Cancelled';delete r.validation_context;
 for(const replaced of [false,true]){
  if(replaced)r.abandonment={worker_termination:'unverified',reason:'Replaced',replacement_run_id:'new'};
  b.renderer.render(r,{mode:'company'});
  b.button('Collapse phases')?.click();
  assert.match(b.host.querySelector('.wr-summary').textContent,/1 last reported running/);
  const group=b.host.querySelector('.wr-validation-group');
  assert.match(group.textContent,/Last reported running/);
  assert.doesNotMatch(group.textContent,/Running – progress warning/);
  assert.match(b.host.textContent,/worker termination unverified/i);
 }
 b.renderer.clear();
});

test('mobile links out of expanded validation clear the following phases',()=>{
 const b=browser(undefined,undefined,true,{matches:false,addEventListener(){},removeEventListener(){}}),r=validationRecord();
 r.save_required=true;
 const create=b.doc.createElement,parent=r.validation_context.parent_id;
 const positions={[parent]:100,prep:240,audit:380,save:560,readback:700};
 b.doc.createElement=tag=>{
  const node=create(tag),original=node.getBoundingClientRect;
  node.getBoundingClientRect=()=>{
   const y=positions[node.dataset.workflowCard];
   if(y!==undefined)return {left:50,top:y,width:200,height:100,bottom:y+100};
   if(node.className==='wr-validation-group')return {left:40,top:90,width:220,height:400,bottom:490};
   if(node.className.includes('wr-graph'))return {left:0,top:0,width:300,height:820,bottom:820};
   return original();
  };
  return node;
 };
 r.workflow.edges.push({source:'prep',target:'save',kind:'handoff',artifacts:r.workflow.nodes[0].artifacts});
 b.renderer.render(r,{mode:'company'});
 const path=from=>b.host.querySelectorAll('path').find(p=>p.getAttribute('aria-label')?.includes('from '+from+' to SAVE')).getAttribute('d');
 assert.match(path('Scenario validation'),/^M 150 490 /,'stage exits from the group boundary');
 assert.match(path('Prepare models and aggregate'),/^M 250 290 H 2[6-9]\d V /,'earlier phase exits along the right');
 b.renderer.clear();
});

test('phase header replaces only generic supervisor work, preserving an explicit hold',async()=>{
 const b=browser(),r=validationRecord();
 r.supervision={assignments:[{stage:'scenario_validation',next:'continue_current_task'}],
  summary:'Reconcile restored state first'};
 const summary={},details={open:false,addEventListener(){}};
 b.win.WorkReviewGraph={...require('./static/work_review_graph'),create:()=>b.renderer};
 b.doc.hidden=false;b.doc.visibilityState='visible';
 b.doc.getElementById=id=>({'work-review-summary':summary,'work-review-progress':{},'work-review-details':details,
  analysis:{classList:{contains:()=>true}},'analysis-detail-view':{classList:{contains:()=>false}}}[id]);
 b.win.fetch=async url=>new Response(JSON.stringify(url.includes('?')?{runs:[r]}:{run:r}));
 b.win.sessionStorage={getItem:()=>null,setItem(){}};
 const controller=require('./static/review_progress').install(b.win);
 try{
  await controller.showCompany('MU',1);
  assert.match(summary.textContent,/Independent model audit.*Reconcile restored state first/);
  r.validation_context.supervisor_hold=r.supervision.summary;
  await controller.showCompany('MU',1);
  assert.equal(summary.textContent.split('Reconcile restored state first').length,2);
  b.button('Collapse phases').click();
  assert.match(b.host.querySelector('.wr-validation-group').textContent,/Reconcile restored state first/);
  delete r.validation_context.supervisor_hold;
  r.supervision.summary='Current work — scenario validation / continue current task';
  await controller.showCompany('MU',1);
  assert.doesNotMatch(summary.textContent,/continue current task/);
 }finally{controller.hideCompany();b.renderer.clear();}
});

for(const desktop of [true,false])test('cross-phase transfers have their own route on '+(desktop?'desktop':'mobile'),()=>{
 const b=browser(undefined,undefined,true,{matches:desktop,addEventListener(){},removeEventListener(){}}),r=validationRecord();
 r.workflow.nodes.push({id:'last',stage:'scenario_validation',phase:'final_dry_run',kind:'system',
  origin:'activity',label:'Validate',started_at:440,status:'running',elapsed_seconds:3});
 r.validation_phase_ids.push('last');
 for(const source of ['prep','audit'])r.workflow.edges.push({source,target:'last',kind:'handoff',artifacts:r.workflow.nodes[0].artifacts});
 b.renderer.render(r,{mode:'company'});
 const transfers=b.host.querySelectorAll('path').filter(p=>p.dataset.kind==='handoff');
 assert.equal(transfers.length,4);
 assert.match(transfers[2].getAttribute('d'),/V/,'skip an intervening card along the side');
 assert.doesNotMatch(transfers[3].getAttribute('d'),/V/,'adjacent phases have a short vertical edge');
 if(!desktop)assert.match(transfers[0].getAttribute('d'),/V/,'avoid crossing the validation header on mobile');
 b.renderer.clear();
});

test('isolated full review shows the comparison boundary independently of targeted intake',()=>{
 const b=browser(async()=>new Response('{}'));
 const record=run();
 record.routing={version:'fresh_review_v1',sealed:false};
 b.renderer.render(record,{mode:'company'});
 assert.match(b.host.querySelector('.wr-routing').textContent,/Fresh full review.*comparison held/);
 record.routing={...record.routing,sealed:true,hold:'Late omission requires revalidation'};
 b.renderer.render(record,{mode:'company'});
 assert.match(b.host.querySelector('.wr-routing').textContent,/audit sealed.*Late omission/);
 record.routing={...record.routing,reconciled:true,hold:null};
 b.renderer.render(record,{mode:'company'});
 assert.match(b.host.querySelector('.wr-routing').textContent,/predecessor mapping reconciled/);
});
