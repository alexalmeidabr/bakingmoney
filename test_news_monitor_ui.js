const test=require('node:test');const assert=require('node:assert/strict');
const {create}=require('./static/news_monitor');const {dom,settle}=require('./news_monitor_test_support');
const data={summary:{followed_companies:2,stories:2,developing:1,needs_attention:1,updated:0,
 successfully_scanned:1,never_successfully_scanned:1,scan_issues:1},
 companies:[{symbol:'MU',company_name:'Micron',last_success:{checked_at:'2026-12-18T08:00:00Z'},
 last_attempt:{checked_at:'2026-12-18T09:00:00Z',status:'failed',note:'Network unavailable'}},
 {symbol:'NVDA',company_name:'Nvidia',last_success:null,last_attempt:null}],
 stories:[{symbol:'MU',id:'same',company_name:'Micron',title:'HBM news',summary:'Memory disclosure',
 status:'awaiting_approval',development:'developing',updated_at:'2026-12-18T09:00:00Z',
 primary_source:{url:'https://example.org/issuer',label:'Issuer',evidence:'confirmed'}}],total:31,has_more:true};
function harness(fetcher=async()=>new Response(JSON.stringify(data))) {
 const {document,host}=dom(),calls=[],opened=[];
 const reader={...require('./static/company_news'),
  closeMonitorStory(){},openMonitorStory:async()=>{}};
 const win={document,fetch:async(url,options)=>{calls.push({url,options});return fetcher(url,options);},setTimeout,clearTimeout};
 const monitor=create(win,host,reader);
 monitor.configure({openStory:(symbol,id)=>opened.push({symbol,id}),openCompany:symbol=>opened.push({company:symbol}),back(){}});
 return {document,host,calls,opened,reader,monitor,
  button:text=>host.querySelectorAll('button').find(n=>n.textContent===text),
  field:label=>[...host.querySelectorAll('input'),...host.querySelectorAll('select')].find(n=>n.getAttribute('aria-label')===label)};
}
test('dashboard renders all-company coverage and opens a company-scoped story',async()=>{
 const h=harness();await h.monitor.open();
 assert.match(h.host.textContent,/All followed companies/);assert.match(h.host.textContent,/HBM news/);
 assert.match(h.host.textContent,/Network unavailable/);assert.match(h.host.textContent,/Not checked/);
 h.button('HBM news').click();assert.deepEqual(h.opened,[{symbol:'MU',id:'same'}]);
 assert.equal(h.calls.length,1);assert.equal(h.calls[0].options.method,undefined);
 h.monitor.close();
});

test('news column shows the event and decision while excluding legacy execution prose',async()=>{
 const payload=structuredClone(data);Object.assign(payload.stories[0],{
  news_summary:'The company completed an acquisition and assumed employee options.',
  decision_summary:'Review blocked by an error linking recovery records.',
  summary:'HTTP400 archive hash mismatch',reason:'tool_error_scenario_a',execution_log:'attempt_3'});
 const h=harness(async()=>new Response(JSON.stringify(payload)));await h.monitor.open();
 const feed=h.host.querySelector('.monitor-feed');
 assert.match(feed.textContent,/completed an acquisition/);assert.match(feed.textContent,/Decision: Review blocked by an error linking recovery records/);
 assert.doesNotMatch(feed.textContent,/HTTP400|tool_error_scenario_a|attempt_3/);
 h.monitor.close();
});

for(const [kind,message] of [
 ['infrastructure_interruption','The review was interrupted by an execution-environment problem.'],
 ['missing_artifacts','Required review files are missing or unavailable.'],
 ['analytical_validation','The review has unresolved analytical findings.'],
 ['stall','The review has stopped making progress.']
])test(`linked ${kind} has the correct explanation without replacing publisher decision`,async()=>{
 const payload=structuredClone(data);payload.stories[0].review_execution={failures:[{kind,invocation:'scenario_a',reason:'Technical hash_123'}]};
 const h=harness(async()=>new Response(JSON.stringify(payload)));await h.monitor.open();
 assert(h.host.querySelector('.monitor-feed').textContent.includes(message));
 assert.doesNotMatch(h.host.querySelector('.monitor-feed').textContent,/scenario_a|hash_123/);
 if(kind!=='infrastructure_interruption') assert.doesNotMatch(h.host.querySelector('.monitor-feed').textContent,/interrupted|interruption/);
 assert.match(h.host.textContent,/Awaiting approval/);h.monitor.close();
});
test('filters reset pagination and use a single read-only aggregate request',async()=>{
 const h=harness();await h.monitor.open();h.button('Next page').click();await settle();
 assert.equal(new URL(h.calls.at(-1).url,'http://fixture').searchParams.get('offset'),'30');
 h.field('Company').value='NVDA';h.field('Decision').value='reviewing';
 h.field('Development').value='developing';h.field('Search news').value='GPU';
 h.host.querySelector('form').dispatch('submit');await settle();
 const query=new URL(h.calls.at(-1).url,'http://fixture').searchParams;
 assert.equal(query.get('symbol'),'NVDA');assert.equal(query.get('status'),'reviewing');
 assert.equal(query.get('development'),'developing');assert.equal(query.get('q'),'GPU');assert.equal(query.get('offset'),'0');
 assert(h.calls.every(c=>!c.options.method));h.monitor.close();
});
test('leaving monitor aborts the pending request and ignores its late response',async()=>{
 let finish;const h=harness(()=>new Promise(resolve=>finish=resolve));
 const opening=h.monitor.open();h.monitor.close();h.host.textContent='Other page';
 assert.equal(h.calls[0].options.signal.aborted,true);
 finish(new Response(JSON.stringify(data)));await opening;
 assert.equal(h.host.textContent,'Other page');
});

test('company autocomplete resolves tickers and full names, rejects partial names and clears to all companies',async()=>{
 const h=harness();await h.monitor.open();
 let company=h.field('Company');
 assert.equal(company.type,'search');assert.equal(company.getAttribute('list'),h.host.querySelector('datalist').id);
 assert.deepEqual(h.host.querySelector('datalist').children.map(n=>[n.value,n.label]),[['MU','Micron'],['NVDA','Nvidia']]);
 company.value='mic';company.dispatch('input');h.host.querySelector('form').dispatch('submit');await settle();
 assert.equal(h.calls.length,1);assert.match(company.validationMessage,/Choose a matching company/);
 company.value='  mIcRoN ';company.dispatch('input');assert.equal(company.validationMessage,'');
 h.host.querySelector('form').dispatch('submit');await settle();
 assert.equal(new URL(h.calls.at(-1).url,'http://fixture').searchParams.get('symbol'),'MU');
 company=h.field('Company');assert.equal(company.value,'MU');
 company.value='nvda';company.dispatch('input');h.host.querySelector('form').dispatch('submit');await settle();
 assert.equal(new URL(h.calls.at(-1).url,'http://fixture').searchParams.get('symbol'),'NVDA');
 company=h.field('Company');company.value='';company.dispatch('input');h.host.querySelector('form').dispatch('submit');await settle();
 assert.equal(new URL(h.calls.at(-1).url,'http://fixture').searchParams.has('symbol'),false);
 h.monitor.close();
});

test('an ambiguous company name cannot silently select a ticker',async()=>{
 const duplicate={...data,companies:[...data.companies,{symbol:'MU2',company_name:'Micron'}]};
 const h=harness(async()=>new Response(JSON.stringify(duplicate)));await h.monitor.open();
 h.field('Company').value='Micron';h.host.querySelector('form').dispatch('submit');await settle();
 assert.equal(h.calls.length,1);assert.match(h.field('Company').validationMessage,/Choose a matching company/);
 h.monitor.close();
});
test('shared story reader is closed when leaving a monitor story',async()=>{
 const h=harness();let closed=0,request;
 h.reader.closeMonitorStory=()=>closed++;
 h.reader.openMonitorStory=async(host,symbol,id)=>{request={host,symbol,id};host.textContent='Story details';};
 await h.monitor.showStory('NVDA','same');assert.equal(request.symbol,'NVDA');assert.equal(request.id,'same');
 const before=closed;h.monitor.close();assert.equal(closed,before+1);
});

test('filter state survives story navigation and failed refresh can be retried',async()=>{
 let fail=false;const h=harness(async()=>fail?new Response(JSON.stringify({error:'Unavailable'}),{status:503}):new Response(JSON.stringify(data)));
 await h.monitor.open();h.field('Company').value='MU';h.field('Search news').value='HBM';
 h.host.querySelector('form').dispatch('submit');await settle();
 await h.monitor.showStory('MU','same');await h.monitor.open();
 assert.equal(h.field('Company').value,'MU');assert.equal(h.field('Search news').value,'HBM');
 fail=true;h.button('Refresh').click();await settle();assert.match(h.host.textContent,/Could not load News Monitor: Unavailable/);
 fail=false;h.button('Refresh').click();await settle();assert.match(h.host.textContent,/HBM news/);h.monitor.close();
});

test('browser script uses the lexical shared reader and hides Alerts without removing its view',async()=>{
 const vm=require('node:vm'),fs=require('node:fs');const {document,host}=dom();host.id='news-monitor-content';
 const win={document,fetch:async()=>new Response(JSON.stringify(data)),setTimeout,clearTimeout};
 const reader={...require('./static/company_news'),closeMonitorStory(){}};
 const context=vm.createContext({window:win,reader,AbortController,URLSearchParams});
 vm.runInContext('const CompanyNews=reader;'+fs.readFileSync('static/news_monitor.js','utf8'),context);
 await win.NewsMonitor.open();assert.match(host.textContent,/HBM news/);win.NewsMonitor.close();
 const html=fs.readFileSync('static/index.html','utf8');
 assert.match(html,/data-view="alerts" hidden/);assert.match(html,/id="alerts" class="view"/);
 assert.match(html,/data-view="news-monitor">News Monitor/);
});

test('Back during a delayed story request returns to the feed',async()=>{
 const {createController}=require('./static/navigation_history');const h=harness();let finish,goBack;
 const listeners=[];const entries=[];let index=0;
 const history={state:null,replaceState(state){this.state=state;entries[index]=state;},
  pushState(state){entries.splice(++index,Infinity,state);this.state=state;},
  back(){this.go(-1);},
  go(delta){index+=delta;this.state=entries[index];listeners.forEach(fn=>fn({state:this.state}));}};
 const controller=createController({history,eventTarget:{addEventListener(_,fn){listeners.push(fn);}},render:async screen=>{
  if(screen.view==='news-monitor')return screen.detail?h.monitor.showStory(screen.detail.symbol,screen.detail.storyId):h.monitor.open();
  h.monitor.close();return true;
 }});
 h.reader.openMonitorStory=async(_,symbol,id,back)=>{goBack=back;await new Promise(resolve=>finish=resolve);};
 h.monitor.configure({back:()=>controller.back({view:'news-monitor'})});
 await controller.initialize();await controller.navigate({view:'news-monitor'});
 const story={view:'news-monitor',detail:{kind:'news-story',symbol:'MU',storyId:'same'}};
 const opening=controller.navigate(story);await settle();
 try{
  assert.deepEqual(controller.currentScreen(),story);
  goBack();await settle();assert.deepEqual(controller.currentScreen(),{view:'news-monitor'});
  assert.match(h.host.textContent,/HBM news/);
 }finally{finish();await opening;h.monitor.close();}
});

