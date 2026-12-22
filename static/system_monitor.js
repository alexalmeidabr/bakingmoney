/* Passive diagnostics. Untrusted values are rendered through textContent. */
(() => {
  const root=document.getElementById('database-health'); if(!root)return;
  const content=document.getElementById('db-health-content'), tabs=document.getElementById('system-monitor-tabs'), status=document.getElementById('db-health-status');
  let busy=false,snapshot=null,controller=null,selected='Overview',profile='all';
  let loadedAt=null,refreshFailed=false,copyBusy=false;
  const copyButton=document.getElementById('db-health-copy'), exportStatus=document.getElementById('db-health-export-status');
  const fallback=document.getElementById('db-health-chat-fallback'), reportText=document.getElementById('db-health-chat-text');
  copyButton.disabled=true;
  const expanded=new Set();
  const node=(tag,text,parent)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(parent)parent.appendChild(e);return e;};
  const num=v=>Number(v||0).toLocaleString(undefined,{maximumFractionDigits:1});
  const ms=v=>v==null?'Unknown':v<1?'<1 ms':v>=1000?`${num(v/1000)} s`:`${num(v)} ms`;
  const date=v=>v?new Date(v*1000).toLocaleString():'Not observed';
  const sys=()=>{
    const s=snapshot.system||{active:[],recent:[],slow:[],events:[],connections:[],broker:{}};
    if(!s.trace_details)return s;
    const resolve=ids=>(ids||[]).map(id=>s.trace_details[id]).filter(Boolean);
    return {...s,active:resolve(s.active),recent:resolve(s.recent),slow:resolve(s.slow)};
  };
  function table(title,headers,rows,parent=content){
    node('h3',title,parent);const wrap=node('div',undefined,parent);wrap.className='table-wrap';
    const t=node('table',undefined,wrap),h=node('tr',undefined,node('thead',undefined,t)),b=node('tbody',undefined,t);
    headers.forEach(v=>node('th',v,h));
    (rows.length?rows:[['No observations in this window.']]).forEach(row=>{const tr=node('tr',undefined,b);row.forEach(v=>node('td',String(v??'Unknown'),tr));});
  }
  function metrics(kind,title){
    table(title,['Operation','Count','Average','p50 estimate','p95 estimate','Maximum','Errors','Busy/locked'],
      snapshot.metrics.filter(m=>m.kind===kind&&(selected!=='TWS'||profile==='all'||m.label.startsWith(profile+':'))).sort((a,b)=>b.max_ms-a.max_ms)
      .map(m=>[m.label,m.count,ms(m.average_ms),ms(m.p50_ms),ms(m.p95_ms),ms(m.max_ms),m.errors,m.busy_errors]));
  }
  function traces(title,list){
    node('h3',title,content);if(!list.length){node('p','No matching traces in the retained sample.',content);return;}
    list.slice(0,100).forEach(t=>{
      const d=node('details',undefined,content);d.className='monitor-trace';d.open=expanded.has(t.id);
      d.addEventListener('toggle',()=>d.open?expanded.add(t.id):expanded.delete(t.id));
      const current=t.spans.filter(s=>s.duration_ms==null).slice(-1)[0];
      node('summary',`${t.operation} · ${ms(t.duration_ms)} · ${t.outcome} · ${date(t.started_at)}${current?' · '+current.name:''}`,d);
      node('p',`${t.method} ${t.endpoint} · Request ID: ${t.id}${t.parent_id?' · Parent: '+t.parent_id:''}`,d);
      if(t.counters.queue_wait_ms!=null)node('p',`Queue wait: ${ms(t.counters.queue_wait_ms)} · Admission to ${t.outcome==='running'?'now':'completion'}: ${ms(t.admission_to_finish_ms)}`,d);
      node('p','Stage intervals may be nested or overlap: do not add them. Database totals are call time, not an additional stage.',d);
      const timeline=node('div',undefined,d);timeline.className='monitor-timeline';
      t.spans.forEach(s=>{
        const row=node('div',undefined,timeline);row.className='monitor-stage';
        node('span',`${s.name} (${s.profile})${s.failed?' · '+(s.error_category||'failed'):''}`,row);
        const track=node('div',undefined,row);track.className='monitor-track';const bar=node('div',undefined,track);bar.className='monitor-bar';
        bar.style.marginLeft=`${Math.min(100,s.offset_ms/Math.max(1,t.duration_ms)*100)}%`;
        bar.style.width=`${Math.min(100,(s.duration_ms??s.elapsed_ms??0)/Math.max(1,t.duration_ms)*100)}%`;
        node('span',`${ms(s.duration_ms??s.elapsed_ms)}${s.duration_ms==null?' · active':''} · parent ${s.parent_id??'request'}`,row);
      });
      table('Database work',['Operation','Calls','Total call time','Errors'],Object.entries(t.db).map(([k,v])=>[k,v.count,ms(v.duration_ms),v.errors]),d);
      table('Broker / quote counters',['Measurement','Value'],Object.entries(t.counters).map(([k,v])=>[k.replaceAll('_',' '),num(v)]),d);
      if(t.dropped_spans)node('p',`${t.dropped_spans} stage details omitted at the trace limit. Aggregates and counters continue.`,d);
    });
  }
  function events(kind){table('Recent diagnostic events',['Time','Kind','Connection / operation','Category','Code','Request ID'],
    sys().events.filter(e=>(!kind||e.kind===kind)&&(selected!=='TWS'||profile==='all'||e.profile===profile)).map(e=>[date(e.at),e.kind,e.profile||e.operation,e.category,e.code,e.trace_id||'Unlinked event']));}
  function chart(title,kind){
    const points=snapshot.trend.filter(r=>r.kind===kind);node('h3',title,content);if(!points.length){node('p','No observations yet.',content);return;}
    const max=Math.max(1,...points.map(p=>p.p95_ms)),ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 800 150');svg.setAttribute('role','img');svg.setAttribute('aria-label',`${title}. p95 scale 0 to ${num(max)} milliseconds.`);svg.setAttribute('class','monitor-chart');
    const from=Date.now()/1000-snapshot.hours*3600;
    points.forEach(p=>{const dot=document.createElementNS(ns,'circle');dot.setAttribute('cx',10+Math.max(0,(p.timestamp-from)/(snapshot.hours*3600))*780);dot.setAttribute('cy',140-p.p95_ms/max*125);dot.setAttribute('r','3');const tip=document.createElementNS(ns,'title');tip.textContent=`${date(p.timestamp)}: p95 ${ms(p.p95_ms)}, ${p.count} observations`;dot.appendChild(tip);svg.appendChild(dot);});
    content.appendChild(svg);node('p',`5-minute buckets. Approximate p95, scale 0–${num(max)} ms. Blank periods have no observations.`,content);
  }
  function render(){
    content.replaceChildren();const db=snapshot.metrics.filter(m=>m.kind==='db');
    const locks=snapshot.error_totals?.busy??db.reduce((n,m)=>n+(m.busy_errors||0),0),errors=snapshot.error_totals?.database??db.reduce((n,m)=>n+(m.errors||0),0),failures=snapshot.error_totals?.server??snapshot.metrics.filter(m=>m.kind==='http').reduce((n,m)=>n+(m.errors||0),0);
    if(snapshot.coverage?.capacity_truncated){const w=node('p','Incomplete history: totals describe retained samples only; zero errors does not establish an error-free window.',content);w.className='status warning';w.setAttribute('role','alert');}
    if(snapshot.history_error)node('p',snapshot.history_error,content);
    if(snapshot.response_coverage?.truncated){
      const c=snapshot.response_coverage,w=node('p',`Response detail limited: ${c.omitted_spans} spans, ${c.omitted_traces} traces, ${c.omitted_trend} trend samples and ${c.omitted_metrics} metric rows omitted to stay within the response budget. Error totals cover the full retained aggregate sample; tables and charts show returned samples.`,content);
      w.className='status warning';w.setAttribute('role','alert');
    }
    if(selected==='Overview'){
      const k=node('div',undefined,content);k.className='monitor-kpis';
      [['Active HTTP requests',snapshot.active_requests],['Database errors',errors],['Busy / locked',locks],['Server failures',failures]].forEach(([label,value])=>{const c=node('div',undefined,k);c.className='monitor-kpi';node('span',label,c);node('strong',String(value),c);});
      node('p',`Maintenance: ${snapshot.maintenance?'active':'idle'} · Restore recovery marker: ${snapshot.restore_recovery_pending?'present — recovery required':'absent'}`,content);
      traces('Active operations',sys().active);chart('HTTP request duration','http');chart('Database call duration','db');events();
    }else if(selected==='Database'){
      table('Databases',['Database','Size','WAL','Journal mode','Open connections','Free / total pages','Status'],Object.entries(snapshot.databases).map(([n,d])=>[n,`${num(d.bytes/1048576)} MiB`,`${num(d.wal_bytes/1048576)} MiB`,d.journal_mode,snapshot.open_connections[n],`${d.free_pages??'-'} / ${d.page_count??'-'}`,d.error||(d.exists?'Available':'Not created')]));
      table('Current connection and transaction ages',['Database','Connection age','Transaction age'],sys().connections.map(c=>[c.database,ms(c.age_seconds*1000),c.transaction_seconds==null?'No transaction':ms(c.transaction_seconds*1000)]));
      metrics('db','Database calls');metrics('transaction','Transactions');events('database');metrics('backup','Backup and restore requests');
      node('p','Transaction age is not exact write-lock occupancy. Connection ages describe instrumented connections in this process.',content);
    }else if(selected==='API Performance'){
      metrics('api','API outcomes — method and endpoint');metrics('http','Historical HTTP outcomes');metrics('stage','Stage timings');
      traces('Active operations',sys().active);traces('Recent slow or rejected operations',sys().slow||[]);traces('Recent completed operations',sys().recent);
    }else{
      const label=node('label','Connection ',content),select=node('select',undefined,label);select.setAttribute('aria-label','TWS connection filter');
      ['all','live','paper','paper-execution'].forEach(v=>{const o=node('option',v==='all'?'All connections':v,select);o.value=v;});select.value=profile;select.addEventListener('change',()=>{profile=select.value;render();});
      table('Connection and worker state',['Connection','Worker','Queued','Socket (last observed)','Upstream (last event)','Last socket observation','Current trace'],(snapshot.tws_connections||[]).filter(w=>profile==='all'||w.profile===profile).map(w=>{const b=sys().broker[w.profile]||{};return[w.profile,w.worker_state,w.queued??'Not measured',b.connected==null?'Not observed':b.connected?'Connected':'Disconnected',b.upstream||'Not observed',date(b.checked_at),w.current?.trace_id||'None'];}));
      node('p','Paper is the read-only Paper connection. Paper-execution is the dedicated paper order connection. Worker availability does not establish broker connectivity.',content);
      node('p','Broker counters count instrumented API calls, not exact network messages or remaining IBKR pacing allowance.',content);
      table('Recent instrumented API call rates',['Connection','Calls in last second','Calls in last minute'],Object.entries(sys().broker_rates||{}).filter(([p])=>p!=='unknown'&&(profile==='all'||profile===p)).map(([p,r])=>[p,r.last_second,r.last_minute]));
      metrics('broker','Broker API calls and event categories');metrics('stage','Operation durations by connection');events('broker');
      const matches=t=>t.spans.some(s=>s.name.startsWith('tws.')&&(profile==='all'||s.profile===profile));
      traces('Active broker operations',sys().active.filter(matches));traces('Recent broker operations',sys().recent.filter(matches));
    }
    node('h3','Measurement coverage',content);node('p',`Earliest aggregate sample: ${date(snapshot.first_sample_at)}. Server started: ${date(snapshot.observed_since)}.`,content);
    if(snapshot.coverage?.capacity_lost_until)node('p',`Aggregate capacity losses: ${snapshot.coverage.dropped_samples} samples across ${snapshot.coverage.dropped_series} series.`,content);
    node('p',sys().detail_scope||'Detailed tracing starts after this monitoring update.',content);
    if(sys().dropped_traces)node('p',`${sys().dropped_traces} traces omitted at the active-trace limit.`,content);
    (snapshot.notes||[]).forEach(t=>node('p',t,content));
  }
  function choose(name){
    selected=name;tabs.replaceChildren();const names=['Overview','Database','API Performance','TWS'];
    names.forEach((name,index)=>{
      const b=node('button',name,tabs);b.type='button';b.id='monitor-tab-'+index;b.setAttribute('role','tab');
      b.setAttribute('aria-selected',String(name===selected));b.setAttribute('aria-controls','db-health-content');b.setAttribute('tabindex',name===selected?'0':'-1');
      b.addEventListener('click',()=>choose(name));
      b.addEventListener('keydown',e=>{let next=index;if(e.key==='ArrowRight')next=(index+1)%4;else if(e.key==='ArrowLeft')next=(index+3)%4;else if(e.key==='Home')next=0;else if(e.key==='End')next=3;else return;e.preventDefault();choose(names[next]);document.getElementById('monitor-tab-'+next)?.focus();});
      if(name===selected)content.setAttribute('aria-labelledby',b.id);
    });if(snapshot)render();
  }
  async function refresh(){
    if(busy||document.hidden||!root.classList.contains('active'))return;busy=true;controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),10000);
    copyButton.disabled=true;
    try{const r=await fetch(`/api/admin/system-monitor?hours=${document.getElementById('db-health-hours').value}`,{signal:controller.signal}),data=await r.json();if(!r.ok)throw new Error(data.error||'Unable to load diagnostics');snapshot=data;loadedAt=Date.now();refreshFailed=false;render();status.textContent=`Updated ${new Date().toLocaleTimeString()}`;}
    catch(e){refreshFailed=true;status.textContent=`Could not refresh: ${e.message}. Previously loaded data may be stale.`;}
    finally{clearTimeout(timeout);busy=false;controller=null;copyButton.disabled=!snapshot||copyBusy;}
  }
  function saveFile(text,type,name){
    const url=URL.createObjectURL(new Blob([text],{type})),a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  copyButton.addEventListener('click',async()=>{
    if(copyBusy||busy)return;
    if(!snapshot){exportStatus.textContent='Load System Monitor data first.';return;}
    const report=BakingMoneyMonitorReport.build(snapshot,{loadedAt,refreshFailed,selectedHours:document.getElementById('db-health-hours').value});
    copyBusy=true;copyButton.disabled=true;exportStatus.textContent='Copying diagnostic report…';
    try{
      if(typeof navigator==='undefined'||!navigator.clipboard?.writeText)throw new Error('Clipboard unavailable');
      await navigator.clipboard.writeText(report);
      fallback.hidden=true;reportText.value='';exportStatus.textContent='Report copied. Paste it into ChatGPT. It includes the loaded snapshot time and any coverage limits.';
    }catch(error){
      reportText.value=report;fallback.hidden=false;reportText.focus?.();reportText.select?.();
      exportStatus.textContent='Automatic copy is unavailable. Copy the selected report below, or save it as a text file.';
    }finally{copyBusy=false;copyButton.disabled=!snapshot||busy;}
  });
  document.getElementById('db-health-save-report').addEventListener('click',()=>{
    if(reportText.value)saveFile(reportText.value,'text/plain;charset=utf-8','BakingMoney_System_Monitor_Report.txt');
  });
  document.getElementById('db-health-close-report').addEventListener('click',()=>{fallback.hidden=true;reportText.value='';copyButton.focus?.();});
  choose('Overview');document.getElementById('db-health-refresh').addEventListener('click',refresh);document.getElementById('db-health-hours').addEventListener('change',refresh);
  document.getElementById('db-health-download').addEventListener('click',()=>{if(snapshot)saveFile(JSON.stringify(snapshot,null,2),'application/json','BakingMoney_System_Monitor.json');});
  new MutationObserver(()=>{if(root.classList.contains('active'))refresh();else controller?.abort();}).observe(root,{attributes:true,attributeFilter:['class']});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)controller?.abort();else refresh();});
  setInterval(()=>{const active=snapshot&&(snapshot.active_requests||sys().active.length||(snapshot.tws_connections||[]).some(w=>w.queued||w.worker_state==='busy'));if(document.getElementById('db-health-auto').checked&&active)refresh();},30000);
})();
