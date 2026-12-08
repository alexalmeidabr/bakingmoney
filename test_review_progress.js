const test = require('node:test');
const assert = require('node:assert/strict');
const {awaitJob,install} = require('./static/review_progress.js');
const response = (data, status=200) => new Response(JSON.stringify(data), {status,headers:{'Content-Type':'application/json'}});
test('async completion returns original response status and body', async () => {
 const statuses=['running','succeeded'];const updates=[];
 const result=await awaitJob(async url=>{assert.equal(url,'/api/jobs/job-one');const status=statuses.shift();return response({job:{id:'job-one',status,result:status==='succeeded'?{status_code:201,data:{analysis:{id:7}}}:null}});},response({job:{id:'job-one'}},202),{sleep:async()=>{},onProgress:j=>updates.push(j.status)});
 assert.equal(result.status,201);assert.equal((await result.json()).analysis.id,7);assert.deepEqual(updates,['running','succeeded']);
});
test('failed job preserves original API validation error', async()=>{
 const result=await awaitJob(async()=>response({job:{status:'failed',result:{status_code:400,data:{error:'Invalid Base'}}}}),response({job:{id:'bad'}},202));
 assert.equal(result.status,400);assert.equal((await result.json()).error,'Invalid Base');
});
test('interrupted or blocked work is not resubmitted or presented as completed',async()=>{
 for(const status of ['interrupted','blocked']){
  let calls=0;
  await assert.rejects(awaitJob(async()=>{calls++;return response({job:{status}});},response({job:{id:'old'}},202)),/before retrying/);
  assert.equal(calls,1);
 }
});
test('poll deadline bounds active work and never triggers another mutation',async()=>{
 let now=0;let calls=0;
 await assert.rejects(awaitJob(async()=>{calls++;return response({job:{status:'running'}});},response({job:{id:'slow'}},202),{now:()=>now,timeoutMs:10,sleep:async()=>{now+=10;}}),/before retrying/);
 assert.equal(calls,1);
});
test('non-job HTTP202 is preserved unchanged',async()=>{
 const original=response({accepted:true},202);assert.equal(await awaitJob(()=>assert.fail('unexpected poll'),original),original);
});
test('one hung status fetch cannot defeat the polling budget',{timeout:200},async()=>{
 const start=Date.now();
 await assert.rejects(awaitJob(()=>new Promise(()=>{}),response({job:{id:'hung'}},202),{readTimeoutMs:2,timeoutMs:50,sleep:async()=>{}}),/before retrying/);
 assert.ok(Date.now()-start<500);
});
test('reload reconnects and explicit reconciliation releases an interrupted request',async()=>{
 const key=JSON.stringify(['/api/analysis','{}']);const memory={'bakingmoney.pendingJobs':JSON.stringify({[key]:{request:'req-one',id:'old',path:'/api/analysis'}})};
 const calls=[];
 const win={fetch:async(url,init)=>{calls.push([url,init]);return response({job:{id:'old',status:'interrupted',message:'Server restarted'}});},document:{getElementById:()=>null},sessionStorage:{getItem:k=>memory[k],setItem:(k,v)=>memory[k]=v},crypto:{randomUUID:()=> 'req-two'},confirm:()=>true,setTimeout,clearTimeout};
 const controller=install(win);await controller.recoverPending();
 assert.ok(calls.some(([url])=>url==='/api/jobs/old'));assert.ok(calls.every(([,init])=>!init||!init.method));
 assert.equal(controller.releasePending(key),true);assert.deepEqual(JSON.parse(memory['bakingmoney.pendingJobs']),{});
});
test('a rejected replay keeps an uncertain request key for reconciliation',async()=>{
 const key=JSON.stringify(['/api/analysis','{}']);const memory={'bakingmoney.pendingJobs':JSON.stringify({[key]:{request:'uncertain-key',path:'/api/analysis'}})};
 const win={fetch:async(url,init)=>init?.method==='POST'?response({error:'Worker unavailable'},429):response({error:'Not found'},404),document:{getElementById:()=>null},sessionStorage:{getItem:k=>memory[k],setItem:(k,v)=>memory[k]=v},crypto:{randomUUID:()=> 'new-key'},confirm:()=>true,setTimeout,clearTimeout};
 const controller=install(win);await controller.recoverPending();
 assert.equal((await win.fetch('/api/analysis',{method:'POST',body:'{}'})).status,429);
 assert.equal(JSON.parse(memory['bakingmoney.pendingJobs'])[key].request,'uncertain-key');
});
