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

test('targeted routing requires a fresh explicit full replacement and leaves the challenge route separate',async()=>{
 const previous={...old,full_intent:{intent:'full',authorization_id:'initial',reason:'Earlier request'}};
 const c=dom(async(url,init)=>{
  if(init?.method)return reply({error:'fixture stops at POST'},409);
  return url.startsWith('/api/analysis')?reply({analysis:{versions:[{id:7,version_number:1}]}}):
   reply({review_replacement_version:'review_replacement_v1',methodology_hashes:event.replacement.input_hashes,
    targeted_review:{version:'targeted_review_v1'},work_supervisor:{version:'work_supervisor_v1',read_only_replacement:true}});
 });
 const box=api.open(c,previous,()=>{});await settle();
 const field=id=>box.children.find(n=>n.id===id);
 assert.equal(field('replacement-kind').children.find(n=>n.value==='challenge').disabled,true);
 const ack=field('replacement-ack'),supervised=field('replacement-supervised'),consent=field('replacement-full-intent');
 field('replacement-reason').value='New explicit review';
 ack.checked=true;await ack.fire('change');
 const submit=box.children.find(n=>n.textContent==='Abandon and prepare new review');
 assert.equal(submit.disabled,true);
 supervised.checked=true;await supervised.fire('change');assert.equal(submit.disabled,true);
 consent.checked=true;await consent.fire('change');assert.equal(submit.disabled,false);
 await submit.fire('click');
 const posted=JSON.parse(c.calls.find(x=>x.init?.method==='POST').init.body);
 assert.equal(posted.replacement.supervised,true);
 assert.deepEqual(posted.replacement.full_intent,{intent:'full',authorization_id:posted.event_id,reason:posted.reason});
 assert.equal(posted.replacement.save_required,false);
});

test('uncertain replacement needs the exact full authorization on readback',async()=>{
 const spec={...event.replacement,supervised:true,full_intent:{intent:'full',authorization_id:'new',reason:'Fresh work'}};
 const replacement={...fresh,supervisor_version:'work_supervisor_v1',save_required:false,parent_run_id:old.id,
                    input_hashes:spec.input_hashes,full_intent:{...spec.full_intent,authorization_id:'stale'}};
 const c=client(async url=>url.endsWith('/old')?
  reply({run:{...old,abandonment:{event_id:event.event_id,replacement_run_id:'fresh'}}}):reply({run:replacement}));
 await assert.rejects(api.reconcile(c,old,{...event,replacement:spec}),/could not be verified/);
 replacement.full_intent=spec.full_intent;
 assert.deepEqual(await api.reconcile(c,old,{...event,replacement:spec}),replacement);
});

test('Phase 1 replacement requires matching capability and explicit opt-in',async()=>{
 for(const [version,supported,choose] of [['work_supervisor_v1',false,false],['other',true,false],['work_supervisor_v1',true,false],['work_supervisor_v1',true,true]]){
  const c=dom(async(url,init)=>{
   if(init?.method)return reply({error:'fixture stops at POST'},409);
   return url.startsWith('/api/analysis')?reply({analysis:{versions:[{id:7,version_number:1}]}}):
    reply({review_replacement_version:'review_replacement_v1',methodology_hashes:event.replacement.input_hashes,
     work_supervisor:{version,read_only_replacement:supported}});
  });
  const box=api.open(c,old,()=>{});await settle();
  const field=id=>box.children.find(n=>n.id===id);
  const option=field('replacement-supervised');
  assert.equal(option.disabled,!supported||version!=='work_supervisor_v1');
  assert.equal(option.checked,false);
  const reason=field('replacement-reason'),ack=field('replacement-ack');
  reason.value='Explicit decision';await reason.fire('input');
  if(choose){option.checked=true;await option.fire('change');}
  const submit=box.children.find(n=>n.textContent==='Abandon and prepare new review');
  assert.equal(submit.disabled,true);
  ack.checked=true;await ack.fire('change');await submit.fire('click');
  const posts=c.calls.filter(x=>x.init?.method==='POST');assert.equal(posts.length,1);
  const spec=JSON.parse(posts[0].init.body).replacement;
  assert.equal(spec.supervised,choose?true:undefined);assert.equal(spec.save_required,false);
 }
});

test('uncertain Phase 1 request requires matching read-only journal before continuation',async()=>{
 const request={...event,replacement:{...event.replacement,supervised:true}};
 const reload=dom(()=>{throw Error('Pending requests must wait for an explicit status check');});
 reload.sessionStorage.setItem('bakingmoney.reviewReplacement.old',JSON.stringify(request));
 const dialog=api.open(reload,old,()=>{});await settle();
 const option=dialog.children.find(n=>n.id==='replacement-supervised');
 assert(option.checked&&option.disabled);assert.equal(reload.calls.length,0);
 const expected={...fresh,parent_run_id:old.id,save_required:false,supervisor_version:'work_supervisor_v1',
  input_hashes:event.replacement.input_hashes};
 let next;
 const c=client(async url=>url.endsWith('/old')?reply({run:{...old,abandonment:{event_id:event.event_id,replacement_run_id:'fresh'}}}):reply({run:next}));
 c.sessionStorage.setItem('bakingmoney.reviewReplacement.old',JSON.stringify(request));
 for(const mismatch of [{supervisor_version:undefined},{save_required:true},{base_version_id:8},{input_hashes:{}},{review_kind:'challenge'}]){
  next={...expected,...mismatch};
  await assert.rejects(api.reconcile(c,old,request),/verified/);assert.equal(c.saved.size,1);
 }
 next=expected;
 assert.deepEqual(await api.reconcile(c,old,request),expected);assert.equal(c.saved.size,0);
 assert(c.calls.every(x=>!x.init?.method));
 assert.match(api.promptFor(expected),/work_supervisor_v1/);assert.match(api.promptFor(expected),/Do not save/);
});
