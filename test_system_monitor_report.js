const test=require('node:test'),assert=require('node:assert/strict');
const {build,MAX_CHARACTERS}=require('./static/system_monitor_report.js');
function snapshot(){
  const trace={id:'trace-one',parent_id:'admission',method:'JOB',endpoint:'/api/paper-trading/preview',operation:'Preview Plan',outcome:'interrupted',status:500,duration_ms:30000,started_at:1797897600,spans:[{name:'tws.quotes',profile:'paper-execution',duration_ms:29000,offset_ms:10,failed:true,error_category:'timeout'}],db:{'main:SELECT':{count:12,duration_ms:3,errors:0}},counters:{contracts:75,missing_quotes:2,queue_wait_ms:5},dropped_spans:2};
  return {hours:24,active_requests:0,first_sample_at:1797897600,observed_since:1797897600,metrics:[{kind:'http',label:'/api/positions 200',count:10,average_ms:20,p50_ms:15,p95_ms:100,max_ms:200,errors:0,busy_errors:0}],databases:{main:{exists:true,bytes:1048576,wal_bytes:0,journal_mode:'delete'}},open_connections:{main:0},workers:{ai:{running:false,pending:0}},maintenance:false,restore_recovery_pending:false,error_totals:{database:2,busy:0,server:1},coverage:{capacity_truncated:true,dropped_series:3,dropped_samples:4},response_coverage:{truncated:true,omitted_spans:12,omitted_traces:0,omitted_metrics:2,omitted_trend:1},system:{active:[],recent:['trace-one'],slow:['trace-one'],trace_details:{'trace-one':trace},broker:{'paper-execution':{connected:true}},broker_rates:{'paper-execution':{last_second:2,last_minute:20}},events:[{kind:'broker',profile:'paper-execution',at:1797897600,category:'permission',code:354,trace_id:'trace-one'}],dropped_traces:1},tws_connections:[{profile:'paper-execution',worker_state:'idle',queued:0}],account:'PRIVATE_ACCOUNT',payload:{token:'PRIVATE_TOKEN'}};
}
const options={loadedAt:Date.UTC(2026,11,22,7),exportedAt:Date.UTC(2026,11,22,7,1),selectedHours:24};
test('report is pasteable, dated, deduplicated and preserves diagnostic uncertainty',()=>{
  const data=snapshot(),before=JSON.stringify(data),report=build(data,options);
  assert.match(report,/Snapshot loaded in browser \(UTC\): 2026-12-22T07:00:00.000Z/);assert.match(report,/Snapshot age at export: 60 s/);
  assert.match(report,/Loaded time window: last 24 hours/);assert.match(report,/database errors=2/);assert.match(report,/INCOMPLETE/);
  assert.match(report,/omitted spans=12/);assert.match(report,/errors=0, busy\/locked=0/);
  assert.match(report,/outcome=interrupted, status=500/);assert.match(report,/failure=timeout/);assert.match(report,/missing_quotes=2/);
  assert.equal((report.match(/trace-one: Preview Plan/g)||[]).length,1);assert.match(report,/code=354/);
  assert(!report.includes('PRIVATE_ACCOUNT'));assert(!report.includes('PRIVATE_TOKEN'));assert.equal(JSON.stringify(data),before);
});
test('stale snapshots and changed selectors cannot masquerade as fresh requested data',()=>{
  const report=build(snapshot(),{...options,selectedHours:1,refreshFailed:true});
  assert.match(report,/most recent refresh failed/);assert.match(report,/report still contains the loaded 24-hour window/);
  assert.match(report,/socket=connected/);assert.match(report,/last socket observation UTC=N\/A/);
});
test('legacy trace arrays and missing telemetry remain usable without invented health conclusions',()=>{
  const data=snapshot();data.system.recent=Object.values(data.system.trace_details);data.system.slow=[];delete data.system.trace_details;
  assert.match(build(data,options),/Preview Plan/);
  const minimal=build({hours:1,metrics:[]},{exportedAt:options.exportedAt});
  assert.match(minimal,/snapshot load time is unavailable/);assert.match(minimal,/Current active HTTP requests=N\/A/);assert.match(minimal,/No returned observations/);
  assert.throws(()=>build(null),/Load System Monitor/);
});
test('large diagnostics stay below the character limit and disclose compact omissions',()=>{
  const data=snapshot();data.metrics=[];data.system.recent=[];data.system.slow=[];
  for(const kind of ['http','api','db','transaction','stage','broker','worker','backup'])for(let i=0;i<30;i++)data.metrics.push({kind,label:'x'.repeat(180)+i,count:2,max_ms:1000,average_ms:200});
  data.system.active=Array.from({length:6},(_,i)=>'t'+i);
  data.system.trace_details={};for(const id of data.system.active)data.system.trace_details[id]={...snapshot().system.trace_details['trace-one'],id,operation:'x'.repeat(180),endpoint:'x'.repeat(180),spans:Array.from({length:100},()=>({name:'x'.repeat(180),profile:'paper-execution',duration_ms:1000}))};
  const report=build(data,options);assert(report.length<=MAX_CHARACTERS);assert.match(report,/showing 10 of 30/);assert.match(report,/CHARACTER LIMIT REACHED/);
  assert.match(report,/omitted/);assert.match(report,/Export diagnostics JSON/);
});
