const test=require('node:test');const assert=require('node:assert/strict');
const {create}=require('./static/work_review_graph');
const crypto=require('node:crypto').webcrypto;
const settle=()=>new Promise(resolve=>setImmediate(resolve));

// Small DOM boundary double: callbacks, focus, asynchronous dialog close and
// text/tree changes remain real behavior of the renderer under test.
function browser(fetcher) {
 const doc={listeners:{},activeElement:null};
 class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.attrs={};this.dataset={};this.className='';this.listeners={};this.open=false;this.parent=null;this.ownText='';}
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
  getBoundingClientRect(){return {width:0,height:0};}
  get classList(){return {add:n=>this.className+=' '+n,remove:n=>this.className=this.className.split(' ').filter(x=>x!==n).join(' '),toggle:(n,on)=>{this.classList.remove(n);if(on)this.classList.add(n);}};}
  querySelectorAll(selector){const match=n=>selector[0]==='.'?n.className.split(' ').includes(selector.slice(1)):
    selector==='[data-workflow-node]'?Boolean(n.dataset.workflowNode):n.tagName===selector;
   return this.children.flatMap(n=>[...(match(n)?[n]:[]),...n.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
 }
 doc.createElement=tag=>new Element(tag);doc.createElementNS=(ns,tag)=>new Element(tag);
 doc.createTextNode=text=>{const n=new Element('#text');n.textContent=text;return n;};
 doc.addEventListener=(name,fn)=>(doc.listeners[name]??=[]).push(fn);
 doc.dispatch=(name,event)=>{for(const fn of doc.listeners[name]||[])fn(event);};
 doc.body=new Element('body');doc.activeElement=doc.body;
 const host=new Element('div');doc.body.append(host);
 const win={document:doc,fetch:fetcher,crypto,setTimeout,clearTimeout};
 const renderer=create(win,host,()=>{});
 const button=name=>host.querySelectorAll('button').find(n=>n.textContent===name||n.getAttribute('aria-label')===name);
 return {doc,host,win,renderer,button};
}
function run(id='run') {return {id,symbol:'MU',base_version_id:1,status:'running',stages:{save:{}},workflow:{nodes:[
 {id:'a',kind:'agent',label:'Author',status:'completed',artifacts:[]},
 {id:'b',kind:'system',label:'Save',status:'pending',artifacts:[]}
],edges:[]}};}
test('real renderer toggles kinds and Escape exits expanded mode after toolbar focus changes',()=>{
 const b=browser(async()=>new Response('{}'));b.renderer.render(run(),{mode:'active',versionId:1});
 assert.match(b.host.textContent,/Author/);assert.match(b.host.textContent,/System step/);
 b.button('Hide coordinator & system steps').click();
 assert.equal(b.host.querySelectorAll('.wr-node').length,1);
 b.button('Expand graph').click();assert.match(b.host.className,/wr-expanded/);
 b.doc.dispatch('keydown',{key:'Escape'});assert.doesNotMatch(b.host.className,/wr-expanded/);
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
 assert.match(openDialog().querySelector('p').textContent,/Not recorded/);
 assert.doesNotMatch(openDialog().querySelector('p').textContent,/0s$/);
 b.button('Details and files for Immediate check').click();
 assert.match(openDialog().querySelector('p').textContent,/0s$/);
 b.renderer.clear();
});
