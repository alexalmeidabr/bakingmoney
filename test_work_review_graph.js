const test = require('node:test');
const assert = require('node:assert/strict');
const { visibleGraph, levels, readArtifact, selectRun } = require('./static/work_review_graph');

test('desktop fit includes the whole graph in both dimensions without enlarging small graphs; mobile keeps readable rows',()=>{
 const {fitScale}=require('./static/work_review_graph');
 assert.equal(fitScale(3200,700,1920,600,true),.6);
 assert.equal(fitScale(1800,1200,1920,600,true),.5);
 assert.equal(fitScale(900,400,1920,600,true),1);
 assert.equal(fitScale(3200,700,390,600,false),1);
 assert.equal(fitScale(0,0,0,0,true),1);
});

test('arrows attach to right/left on desktop and bottom/top on mobile with scrolled bounds',()=>{
 const {edgePath}=require('./static/work_review_graph');
 const root={left:-100,top:-200};
 const a={left:-80,top:-170,width:100,height:40,bottom:-130};
 const b={left:180,top:30,width:120,height:60,bottom:90};
 assert.equal(edgePath(a,b,root,true),'M 120 50 C 198.5 50, 198.5 260, 277 260');
 assert.equal(edgePath(a,b,root,false),'M 70 70 C 70 148.5, 340 148.5, 340 227');
});

test('layout redraws on breakpoint changes and releases its media and size observers',()=>{
 const {horizontalGraph,observeGraph}=require('./static/work_review_graph');
 const media={matches:false,addEventListener(type,fn){assert.equal(type,'change');this.listener=fn;},
  removeEventListener(type,fn){assert.equal(type,'change');assert.equal(fn,this.listener);this.listener=null;}};
 let observed,disconnected=false,draws=0;
 const win={matchMedia:query=>{assert.equal(query,'(min-width: 1024px)');return media;},
  ResizeObserver:class{constructor(fn){this.fn=fn;}observe(node){observed=node;}disconnect(){disconnected=true;}}};
 const graph={};const observer=observeGraph(win,graph,()=>draws++);
 assert.equal(observed,graph);assert.equal(horizontalGraph(win),false);
 media.matches=true;media.listener();assert.equal(horizontalGraph(win),true);assert.equal(draws,1);
 media.matches=false;media.listener();assert.equal(horizontalGraph(win),false);assert.equal(draws,2);
 observer.disconnect();assert(disconnected);assert.equal(media.listener,null);
});

test('company history includes unsaved challenges while viewed-version provenance stays separate',()=>{
 const closed={id:'challenge',status:'completed',review_outcome:'no_change',base_version_id:7,stages:{save:{}}};
 const producer={id:'producer',status:'completed',stages:{save:{saved_version_id:7}}};
 assert.equal(selectRun([closed,producer],'company',7).id,'challenge');
 assert.equal(selectRun([closed,producer],'viewed',7).id,'producer');
 assert.equal(selectRun([{id:'active',status:'running'},closed],'company',7).id,'active');
});

const fixture = {nodes:[
 {id:'a',kind:'agent'}, {id:'lead',kind:'coordinator'},
 {id:'gate',kind:'system'}, {id:'b',kind:'agent'}
],edges:[
 {source:'a',target:'lead',kind:'handoff',artifacts:[{path:'one.md'}]},
 {source:'lead',target:'gate',kind:'dependency'},
 {source:'gate',target:'b',kind:'handoff',artifacts:[{path:'two.md'}]}
]};
test('hiding coordinator/system work preserves sequence without inventing agent handoffs',()=>{
 const graph=visibleGraph(fixture,false,false);
 assert.deepEqual(graph.nodes.map(n=>n.id),['a','b']);
 assert.deepEqual(graph.edges,[{source:'a',target:'b',kind:'dependency',artifacts:[],viaHidden:true}]);
 assert.deepEqual(levels(graph).map(row=>row.map(n=>n.id)),[['a'],['b']]);
 assert.equal(visibleGraph(fixture,true,false).nodes.length,4);
});
test('parallel authors share a rank and old attempts are opt-in',()=>{
 const graph={nodes:[{id:'gate',kind:'system'},{id:'a',kind:'agent'},{id:'b',kind:'agent'},
  {id:'old',kind:'agent',historical:true}],edges:[{source:'gate',target:'a'},{source:'gate',target:'b'}]};
 assert.deepEqual(levels(visibleGraph(graph,true,false)).map(row=>row.map(n=>n.id)),[['gate'],['a','b']]);
 assert.equal(visibleGraph(graph,true,true).nodes.length,4);
});
test('coordinator-only history preserves recorded nodes and edges without exposing other old attempts',()=>{
 const graph={nodes:[
  {id:'author',kind:'agent'},
  {id:'task',kind:'coordinator',origin:'activity',historical:true,status:'superseded'},
  {id:'lead',kind:'coordinator',origin:'stage',stage:'lead'},
  {id:'old-lead',kind:'coordinator',origin:'stage',historical:true},
  {id:'old-author',kind:'agent',historical:true}
 ],edges:[{source:'author',target:'task',kind:'handoff',artifacts:[{path:'original.md'}]},
  {source:'task',target:'lead',kind:'dependency',artifacts:[]}]};
 const before=structuredClone(graph);
 const visible=visibleGraph(graph,true,false,true);
 assert.deepEqual(visible.nodes.map(n=>n.id),['author','task','lead']);
 assert.deepEqual(visible.edges,graph.edges);
 assert.deepEqual(levels(visible).map(row=>row.map(n=>n.id)),[['author'],['task'],['lead']]);
 assert.deepEqual(visibleGraph(graph,false,false,true).nodes.map(n=>n.id),['author','lead']);
 assert.equal(visibleGraph(graph,true,true).nodes.length,5);
 assert.deepEqual(graph,before);
});
test('one visible handoff arrow retains every file from repeated source references',()=>{
 const first={path:'one.md',sha256:'a'.repeat(64),bytes:10};
 const second={path:'two.md',sha256:'b'.repeat(64),bytes:20};
 const graph=visibleGraph({nodes:[{id:'a',kind:'agent'},{id:'b',kind:'agent'}],edges:[
  {source:'a',target:'b',kind:'handoff',artifacts:[first]},
  {source:'a',target:'b',kind:'handoff',artifacts:[second,first]}
 ]});
 assert.equal(graph.edges.length,1);assert.deepEqual(graph.edges[0].artifacts,[first,second]);
});
test('viewed version cannot select an unrelated running review',()=>{
 const runs=[{id:'new',status:'running',stages:{save:{}}},
  {id:'old',status:'completed',stages:{save:{saved_version_id:7}}}];
 assert.equal(selectRun(runs,'viewed',7).id,'old');
 assert.equal(selectRun(runs,'viewed',8),null);
 assert.equal(selectRun(runs,'active',7).id,'new');
 assert.equal(selectRun([runs[1]],'active',7),null);
});
test('historical producing view selects the original saved version, not its restarted run',()=>{
 const history={id:'same-run',status:'historical',version_view:{saved_version_id:7,historical:true},
  stages:{save:{saved_version_id:7}}};
 const active={id:'same-run',status:'running',stages:{save:{}}};
 assert.equal(selectRun([active,history],'viewed',7),history);
 assert.equal(selectRun([active,history],'active',7),active);
 assert.equal(selectRun([history],'viewed',8),null);
 assert.equal(selectRun([{...history,version_view:{saved_version_id:8,historical:true}}],'viewed',7),null);
});
test('artifact reader assembles verified chunks and keeps original UTF-8 bytes',async()=>{
 const crypto=require('node:crypto').webcrypto;
 const bytes=Buffer.from('# Résumé\r\nOriginal text\r\n');
 const sha256=Buffer.from(await crypto.subtle.digest('SHA-256',bytes)).toString('hex');
 let reads=0;
 const fetcher=async url=>{
  reads++;const offset=Number(new URL(url,'http://fixture').searchParams.get('offset'));
  const end=Math.min(offset+5,bytes.length);
  return new Response(JSON.stringify({sha256,bytes:bytes.length,offset,next_offset:end,
   complete:end===bytes.length,content_base64:bytes.subarray(offset,end).toString('base64')}));
 };
 const output=await readArtifact(fetcher,crypto,'/file',{sha256,bytes:bytes.length});
 assert.equal(output.text,bytes.toString());assert.deepEqual(Buffer.from(output.bytes),bytes);assert(reads>1);
 await assert.rejects(readArtifact(fetcher,crypto,'/file',{sha256:'f'.repeat(64),bytes:bytes.length}),/match/);
});
test('corrupt artifact bytes and nonadvancing reads cannot produce a preview',async()=>{
 const crypto=require('node:crypto').webcrypto;
 const pin={sha256:'a'.repeat(64),bytes:4};
 const fake=async()=>new Response(JSON.stringify({...pin,offset:0,next_offset:4,complete:true,content_base64:'dGVzdA=='}));
 await assert.rejects(readArtifact(fake,crypto,'/file',pin),/hash/i);
 const stuck=async()=>new Response(JSON.stringify({...pin,offset:0,next_offset:0,complete:false,content_base64:''}));
 await assert.rejects(readArtifact(stuck,crypto,'/file',pin),/range/i);
});

test('blocker guidance retains the recorded reason and affected stages',()=>{
 const {blockerText}=require('./static/work_review_graph');
 const text=blockerText({stage:'evidence_verifier',category:'analytical_validation',
  reason:'Source mismatch.',next_step:'Revalidate the amended pack.',affected_stages:['lead','scenario_a']});
 assert.match(text,/Source mismatch.*Revalidate the amended pack.*lead, scenario_a/);
});

test('current phase is shared by Work Review and linked News Monitor without inventing dispatch or hiding blockers',()=>{
 const ui=require('./static/work_review_graph'),news=require('./static/company_news');
 const r={presentation_label:'Running',validation_context:{parent_id:'stage:scenario_validation:v',
   active_phases:[{id:'phase1',phase:'economic_challenge'}],parent_progress_warning:true},
   unresolved_blockers:[{category:'analytical_validation',reason:'Still unresolved'}]};
 assert.match(ui.reviewStatus(r),/Running.*Independent model audit/);
 assert.match(news.failureText(r),/Independent model audit.*Stage progress overdue.*Still unresolved/);
 r.validation_context.supervisor_hold='Reconcile committed host dispatch before retiring its binding';
 assert.match(ui.reviewStatus(r),/Independent model audit.*Reconcile committed host dispatch/);
 assert.match(news.failureText(r),/Reconcile committed host dispatch.*Still unresolved/);
 delete r.validation_context;
 assert.equal(ui.reviewStatus(r),'Running');
 assert.doesNotMatch(news.failureText(r),/Independent model audit/);
});
