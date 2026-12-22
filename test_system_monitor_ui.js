const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function fixture(deduplicated=false,clipboardMode='success'){
  class Element{
    constructor(){this.children=[];this.events={};this.style={};this.value='24';this.checked=false;this.attributes={};this.classList={contains:()=>true};}
    appendChild(n){this.children.push(n);} replaceChildren(){this.children=[];}
    setAttribute(k,v){this.attributes[k]=v;} addEventListener(k,f){this.events[k]=f;} click(){} focus(){this.focused=true;} select(){this.selected=true;}
  }
  const elements=new Map(),listeners={},timers=[];
  const doc={hidden:false,getElementById(id){if(!elements.has(id))elements.set(id,new Element());return elements.get(id);},createElement:()=>new Element(),createElementNS:()=>new Element(),addEventListener(k,f){listeners[k]=f;}};
  let fetches=0,fail=false,downloaded=false,copied=null;
  const trace={id:'trace-id',parent_id:'parent-id',method:'POST',operation:'Preview Plan',endpoint:'/api/paper-trading/preview',duration_ms:1200,started_at:1,outcome:'partial success',db:{'main:SELECT':{count:4,duration_ms:2,errors:0}},counters:{blocked_contracts:1},spans:[{id:1,name:'tws.quotes',profile:'paper-execution',offset_ms:0,duration_ms:1100}],dropped_spans:2};
  const data={hours:24,active_requests:0,metrics:[{kind:'api',label:'<img onerror=alert(1)>',count:1,max_ms:1200}],trend:[],databases:{main:{exists:true,bytes:1024}},open_connections:{},tws_connections:[{profile:'paper-execution',worker_state:'available'}],notes:[],coverage:{capacity_truncated:true},system:{active:[],recent:[trace],slow:[trace],events:[],connections:[],broker:{},broker_rates:{},detail_scope:'Bounded details'}};
  if(deduplicated){data.system.trace_details={[trace.id]:trace};data.system.recent=[trace.id];data.system.slow=[trace.id];data.response_coverage={truncated:true,omitted_spans:12,omitted_traces:0,omitted_trend:5,omitted_metrics:1};data.error_totals={database:17,busy:2,server:3};}
  const context={document:doc,MutationObserver:class{observe(){}},AbortController,Blob,URL:{createObjectURL(){downloaded=true;return 'blob:test';},revokeObjectURL(){}},setTimeout:()=>1,clearTimeout(){},setInterval(f){timers.push(f);},fetch:async(url)=>{assert.match(url,/\/api\/admin\/system-monitor\?hours=24/);fetches++;if(fail)throw Error('offline');return{ok:true,json:async()=>data};}};
  if(clipboardMode!=='missing')context.navigator={clipboard:{async writeText(text){if(clipboardMode==='denied')throw Error('Denied');copied=text;}}};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('static/system_monitor_report.js','utf8'),context);
  vm.runInContext(fs.readFileSync('static/system_monitor.js','utf8'),context);
  const texts=()=>{const out=[];const walk=e=>{if(e.textContent)out.push(e.textContent);e.children.forEach(walk);};walk(elements.get('db-health-content'));return out.join('\n');};
  const choose=name=>elements.get('system-monitor-tabs').children.find(e=>e.textContent===name).events.click();
  return{elements,data,doc,timers,texts,choose,fetches:()=>fetches,fail:()=>{fail=true;},downloaded:()=>downloaded,copied:()=>copied};
}
test('four tabs show safe diagnostics, linked traces and independent connections',async()=>{
  const f=fixture();await f.elements.get('db-health-refresh').events.click();
  assert.match(f.texts(),/Database errors/);assert.match(f.texts(),/Incomplete history/);
  f.choose('API Performance');assert.match(f.texts(),/<img onerror=alert\(1\)>/);assert.match(f.texts(),/Preview Plan/);assert.match(f.texts(),/Parent: parent-id/);assert.match(f.texts(),/do not add/);assert.match(f.texts(),/2 stage details omitted/);
  f.choose('TWS');assert.match(f.texts(),/paper-execution/);assert.match(f.texts(),/not exact network messages/);assert.match(f.texts(),/Not observed/);
  f.choose('Database');assert.match(f.texts(),/Current connection and transaction ages/);
  f.elements.get('db-health-download').events.click();assert(f.downloaded());
  f.fail();await f.elements.get('db-health-refresh').events.click();assert.match(f.elements.get('db-health-status').textContent,/stale/);
});
test('refresh is opt-in, stops when idle and never runs while hidden',async()=>{
  const f=fixture();await f.elements.get('db-health-refresh').events.click();
  f.timers[0]();assert.equal(f.fetches(),1);
  f.elements.get('db-health-auto').checked=true;f.timers[0]();assert.equal(f.fetches(),1);
  f.data.active_requests=1;f.timers[0]();await new Promise(r=>setImmediate(r));assert.equal(f.fetches(),2);
  f.doc.hidden=true;f.timers[0]();assert.equal(f.fetches(),2);
});
test('deduplicated trace references resolve in API and TWS views with explicit budget coverage',async()=>{
  const f=fixture(true);await f.elements.get('db-health-refresh').events.click();
  assert.match(f.texts(),/Response detail limited: 12 spans/);assert.match(f.texts(),/17/);
  f.choose('API Performance');assert.match(f.texts(),/Preview Plan/);assert.match(f.texts(),/Parent: parent-id/);
  f.choose('TWS');assert.match(f.texts(),/Preview Plan/);assert.match(f.texts(),/tws.quotes/);
});
test('one click copies all-tab diagnostics with snapshot metadata and flags a later failed refresh',async()=>{
  const f=fixture(true);assert.equal(f.elements.get('db-health-copy').disabled,true);
  await f.elements.get('db-health-refresh').events.click();assert.equal(f.elements.get('db-health-copy').disabled,false);
  f.choose('Database');await f.elements.get('db-health-copy').events.click();
  assert.match(f.copied(),/BakingMoney System Monitor/);assert.match(f.copied(),/Snapshot loaded in browser \(UTC\): 20/);
  assert.match(f.copied(),/Preview Plan/);assert.match(f.copied(),/paper-execution/);assert.match(f.copied(),/database errors=17/);
  assert.match(f.elements.get('db-health-export-status').textContent,/Report copied/);assert.equal(f.fetches(),1);
  f.fail();await f.elements.get('db-health-refresh').events.click();await f.elements.get('db-health-copy').events.click();
  assert.match(f.copied(),/most recent refresh failed/);
});
for(const mode of ['denied','missing'])test(`clipboard ${mode} offers selectable text and text-file fallback`,async()=>{
  const f=fixture(true,mode);await f.elements.get('db-health-refresh').events.click();await f.elements.get('db-health-copy').events.click();
  assert.equal(f.elements.get('db-health-chat-fallback').hidden,false);const text=f.elements.get('db-health-chat-text');
  assert.match(text.value,/diagnostic report v1/);assert.equal(text.selected,true);assert.equal(text.focused,true);
  f.elements.get('db-health-save-report').events.click();assert.equal(f.downloaded(),true);
  f.elements.get('db-health-close-report').events.click();assert.equal(f.elements.get('db-health-chat-fallback').hidden,true);assert.equal(text.value,'');
});
