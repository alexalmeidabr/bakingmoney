const test=require('node:test');const assert=require('node:assert/strict');
const api=require('./static/review_replacement.js');
const reply=(data,status=200)=>new Response(JSON.stringify(data),{status});
const old={id:'old',symbol:'TEST',revision:4,review_kind:'full'};
const event={event_id:'fixed-event',expected_revision:4,reason:'Explicitly abandoned',acknowledge_unverified_workers:true,
 replacement:{run_id:'fresh',symbol:'TEST',base_version_id:7,input_hashes:{a:'b'.repeat(64)},review_kind:'full',save_required:false}};
const fresh={id:'fresh',symbol:'TEST',replaces_run_id:'old',base_version_id:7,review_kind:'full'};
function client(fetcher){const saved=new Map(),calls=[];return {saved,calls,sessionStorage:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,v),removeItem:k=>saved.delete(k)},fetch:async(url,init)=>{calls.push({url,init});return fetcher(url,init);}};}

test('one explicit replacement preserves exact request and verifies both records',async()=>{
 const c=client(async(url,init)=>init?.method?reply({}):url.endsWith('/old')?
  reply({run:{...old,abandonment:{event_id:event.event_id,replacement_run_id:'fresh'}}}):reply({run:fresh}));
 assert.deepEqual(await api.submitOnce(c,old,event),fresh);
 const writes=c.calls.filter(x=>x.init?.method);assert.equal(writes.length,1);assert.deepEqual(JSON.parse(writes[0].init.body),event);
 assert.equal(c.saved.size,0);
 assert.match(api.promptFor(fresh),/work_review_run_id: "fresh"/);assert.match(api.promptFor(fresh),/read-only dry run/);
 assert.match(api.promptFor(fresh),/scope with Alex/);assert.match(api.promptFor(fresh),/Separate|separate/);
});
test('lost response retains stable identity and only GET reconciliation follows',async()=>{
 let complete=false;const c=client(async(url,init)=>{
  if(init?.method){complete=true;throw Error('Connection lost after commit');}
  return url.endsWith('/old')?reply({run:{...old,abandonment:complete?{event_id:event.event_id,replacement_run_id:'fresh'}:undefined}}):reply({run:fresh});
 });
 await assert.rejects(api.submitOnce(c,old,event),/lost/);assert.equal(c.saved.size,1);
 await assert.rejects(api.submitOnce(c,old,event),/will not be resent/);
 assert.deepEqual(await api.reconcile(c,old,event),fresh);
 assert.equal(c.calls.filter(x=>x.init?.method).length,1);assert.equal(c.saved.size,0);
});
test('pending replacement inventory is company scoped and survives reload',()=>{
 const saved=new Map([['bakingmoney.reviewReplacement.old',JSON.stringify(event)],
  ['bakingmoney.reviewReplacement.other',JSON.stringify({...event,replacement:{...event.replacement,symbol:'OTHER'}})]]);
 const win={sessionStorage:{get length(){return saved.size;},key:i=>[...saved.keys()][i],getItem:k=>saved.get(k)}};
 assert.deepEqual(api.pendingRequests(win,'TEST'),[{run_id:'old',event}]);
});
test('unconfirmed and mismatched records never imply success or authorize another POST',async()=>{
 for(const run of [old,{...old,abandonment:{event_id:'other',replacement_run_id:'fresh'}}]){
  const c=client(async()=>reply({run}));c.sessionStorage.setItem('bakingmoney.reviewReplacement.old',JSON.stringify(event));
  await assert.rejects(api.reconcile(c,old,event),/not confirmed/);assert.equal(c.saved.size,1);assert(c.calls.every(x=>!x.init?.method));
 }
});
test('explicit revision conflict does not automatically retry with a different revision',async()=>{
 const c=client(async()=>reply({error:'Review changed'},409));
 await assert.rejects(api.submitOnce(c,old,event),/Review changed/);assert.equal(c.calls.length,1);assert.equal(c.saved.size,0);
});

function dom(fetcher){
 const c=client(fetcher);const doc={};
 class Element{
  constructor(tag){this.tagName=tag;this.children=[];this.handlers={};this.textContent='';this.value='';this.checked=false;this.open=false;this.disabled=false;}
  append(...nodes){this.children.push(...nodes);}setAttribute(k,v){this[k]=v;}
  addEventListener(k,fn){this.handlers[k]=fn;}showModal(){this.open=true;}close(){this.open=false;this.handlers.close?.();}remove(){}
  async fire(k){return this.handlers[k]?.();}
 }
 doc.createElement=t=>new Element(t);doc.body=new Element('body');c.document=doc;c.crypto={randomUUID:(()=>{let n=0;return()=> 'uuid-'+(++n);})()};c.navigator={clipboard:{writeText:async()=>{}}};return c;
}
const settle=()=>new Promise(r=>setImmediate(r));
test('dialog requires a reason and acknowledgement and never mutates just by opening',async()=>{
 const c=dom(async url=>url.startsWith('/api/analysis')?reply({analysis:{versions:[{id:7,version_number:1},{id:8,version_number:2}]}}):reply({review_replacement_version:'review_replacement_v1',methodology_hashes:{a:'b'}}));
 const box=api.open(c,old,()=>{});await settle();await settle();
 const confirm=box.children.find(n=>n.textContent==='Abandon and prepare new review');const reason=box.children.find(n=>n.id==='replacement-reason');const ack=box.children.find(n=>n.id==='replacement-ack');
 assert.equal(confirm.disabled,true);reason.value='A reason';await reason.fire('input');assert.equal(confirm.disabled,true);
 ack.checked=true;await ack.fire('change');assert.equal(confirm.disabled,false);assert.equal(c.calls.length,2);assert(c.calls.every(x=>!x.init?.method));
 assert(box.children.some(n=>n.textContent.includes('Base ID 8')));
});
test('navigation while readiness reads are pending cannot enable a stale mutation',async()=>{
 let resolve;const c=dom(()=>new Promise(r=>resolve=r));let current=true;
 const box=api.open(c,old,()=>{},()=>current);current=false;resolve(reply({}));await settle();
 assert.equal(box.children.find(n=>n.textContent==='Abandon and prepare new review').disabled,true);
 assert(c.calls.every(x=>!x.init?.method));
});
