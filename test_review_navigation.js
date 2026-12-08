const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const vm=require('node:vm');
const source=fs.readFileSync('static/app.js','utf8');
function code(name){const start=source.indexOf(`async function ${name}()`);const end=source.indexOf('\nasync function ',start+10);return source.slice(start,end);}
for(const [name,state,status] of [['rerunScenarios','analysisDetailState','analysisDetailStatus'],['rerunAlertDetailScenarios','alertDetailAnalysisState','alertDetailKeyvarsStatusEl']]){
 for(const failed of [false,true])test(`${name} ignores a late ${failed?'error':'success'} after navigation`,async()=>{
  let finish;let renders=0;const promise=new Promise(resolve=>finish=resolve);
  const ctx={navigationRenderGeneration:1,[state]:{symbol:'AAA',version:{id:1}},[status]:{textContent:'',className:''},chooseRerunDestination:()=>({destination:'new_version'}),fetch:()=>promise,extractErrorMessage:p=>p.error,renderAnalysisDetail:()=>renders++,renderAlertDetailVariablesTable:()=>renders++,loadAnalysis:()=>{},isEditingVariables:false,isEditingBusinessModel:false,alertDetailIsEditingVariables:false};
  vm.createContext(ctx);vm.runInContext(code(name)+`;this.run=${name};`,ctx);
  const running=ctx.run();ctx.navigationRenderGeneration++;ctx[state]={symbol:'BBB',version:{id:2}};ctx[status].textContent='B status';
  finish({ok:!failed,json:async()=>failed?{error:'A failed'}:{analysis:{symbol:'AAA',version:{id:3,version_number:3}}}});await running;
  assert.equal(ctx[state].symbol,'BBB');assert.equal(ctx[status].textContent,'B status');assert.equal(renders,0);
 });
}
