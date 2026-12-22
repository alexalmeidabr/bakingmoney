const test = require('node:test');
const assert = require('node:assert/strict');
const { visibleGraph, levels, readArtifact, selectRun } = require('./static/work_review_graph');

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
