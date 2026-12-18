const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {dom,settle}=require('./news_monitor_test_support');

function readerHarness(fetcher){
 const {document,host}=dom();const company=document.createElement('div');company.id='analysis-news-panel';
 const tab=document.createElement('button');tab.id='analysis-detail-news-tab';document.body.append(company,tab);
 let disconnected=0;const calls=[];
 const context=vm.createContext({document,URL,URLSearchParams,AbortSignal,
  fetch:async url=>{calls.push(url);return fetcher(url);},
  ResizeObserver:class{observe(){}disconnect(){disconnected++;}}});
 vm.runInContext(fs.readFileSync('static/company_news.js','utf8')+';this.reader=CompanyNews;',context);
 return {document,host,company,tab,reader:context.reader,calls,disconnected:()=>disconnected};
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
