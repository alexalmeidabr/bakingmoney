const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {dom,settle}=require('./news_monitor_test_support');

function readerHarness(fetcher,layout=false){
 const {document,host}=dom();
 if(layout){
  const create=document.createElement;
  document.createElement=tag=>{const node=create(tag);node.clientWidth=100;node.clientHeight=100;
   node.getBoundingClientRect=()=>({left:0,top:0,bottom:40,width:100,height:40});return node;};
 }
 const company=document.createElement('div');company.id='analysis-news-panel';
 const tab=document.createElement('button');tab.id='analysis-detail-news-tab';document.body.append(company,tab);
 let disconnected=0;const calls=[],observers=[];
 const context=vm.createContext({document,URL,URLSearchParams,AbortSignal,
  fetch:async url=>{calls.push(url);return fetcher(url);},
  ResizeObserver:class{constructor(draw){observers.push(draw);}observe(){}disconnect(){disconnected++;}}});
 vm.runInContext(fs.readFileSync('static/company_news.js','utf8')+';this.reader=CompanyNews;',context);
 return {document,host,company,tab,reader:context.reader,calls,disconnected:()=>disconnected,
  redraw:()=>observers.at(-1)()};
}
function response(title='News',agents=[]){return new Response(JSON.stringify({story:{title,status:'no_change',development:'developing',summary:'Summary',revision:1,sources:[],agents},history:[]}));}

test('shared reader ignores a late monitor story after returning to company News',async()=>{
 let finish;const h=readerHarness(url=>url.includes('/stories/')?new Promise(resolve=>finish=resolve):new Response(JSON.stringify({stories:[],latest_scan:null})));
 const pending=h.reader.openMonitorStory(h.host,'MU','event',()=>{},()=>{});
 h.reader.closeMonitorStory();h.reader.setCompany('NVDA');h.reader.open();await settle();
 const before=h.company.textContent;finish(response('Old MU story'));await pending;
 assert.equal(h.company.textContent,before);assert.match(before,/NVDA News/);assert.doesNotMatch(before,/Old MU/);
 assert(h.calls.at(-1).startsWith('/api/company-news/NVDA?'));assert.equal(h.tab.disabled,false);h.reader.close();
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
