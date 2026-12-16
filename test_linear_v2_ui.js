const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag='div') { this.tagName=tag; this.children=[]; this.attributes={}; this.value=''; this.textContent=''; }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children=children; }
  setAttribute(name,value) { this.attributes[name]=value; }
  getAttribute(name) { return this.attributes[name]; }
  querySelectorAll(selector) {
    const key=selector.slice(1,-1);
    return this.children.flatMap(n=>[n,...n.querySelectorAll(selector)]).filter(n=>n.attributes[key]!==undefined);
  }
}
const text = node=>[node.textContent,...node.children.flatMap(text)].join(' ');
function api() {
  assert(fs.existsSync('static/linear_v2.js'), 'Implement the approved Linear v2 presentation');
  const context={module:{exports:{}},document:{createElement:tag=>new Element(tag)}};
  vm.runInNewContext(fs.readFileSync('static/linear_v2.js','utf8'),context);
  return context.module.exports;
}

test('separate v2 settings preserve signed thresholds and reject empty numbers',()=>{
  const view=api(), root=new Element();
  view.renderSettings(root,{core_min:-3,score_threshold:.3,potential_weight:.05});
  assert.equal(view.readSettings(root).core_min,-3);
  const field=root.querySelectorAll('[data-linear-v2-setting]').find(n=>n.getAttribute('data-linear-v2-setting')==='score_threshold');
  assert(field);field.value='';assert.throws(()=>view.readSettings(root),/finite|required/i);
});

test('explanation shows signed Potential, price/version, limits and Hold exit distinction safely',()=>{
  const view=api(), root=new Element();
  view.renderExplanation(root,{symbol:'<img onerror=alert(1)>',rating:'Hold',allocation_status:'ready',
    analysis_version_id:123,linear_model_version:'linear_v2_2026_12_16',allocation_price_basis:100,
    linear_allocation_score:.4,target_weight_mid:0,linear_effective_cap:5,
    allocation_details:{reason:'Below threshold',potential_status:'unavailable',inputs:{core_net_support:-.5},
      components:{potential_net_adjustment:-.5},contributions:{potential_net_adjustment:-.025},
      gates:[{name:'Return hurdle',value:5,threshold:5.7,passed:false}]}});
  const s=text(root);
  assert.match(s,/123/);assert.match(s,/100/);assert.match(s,/-0.025/);
  assert.match(s,/Hold/);assert.match(s,/zero|exit/i);assert.match(s,/unavailable/i);
  assert.match(s,/<img onerror=alert\(1\)>/);
  assert.equal(root.querySelectorAll('[onerror]').length,0);
});

test('pending allocation explains blocked execution without displaying a liquidation target',()=>{
  const root=new Element();api().renderExplanation(root,{allocation_status:'pending_data',target_weight_mid:null,
    allocation_details:{missing_data:['Core group absent'],reason:'Core group absent'}});
  const s=text(root);assert.match(s,/Pending/i);assert.match(s,/Core group absent/);
  assert.match(s,/unavailable|N\/A/i);assert.match(s,/no executable|blocked/i);
});

test('Action Plan and Simulator v2 detail opens the detail view and masks outdated manual amounts',()=>{
  const source=fs.readFileSync('static/app.js','utf8');
  const render=source.slice(source.indexOf('function renderActionPlanDetail(item)'),source.indexOf('\nasync function openActionPlanDetail'));
  let opened=0;
  const context={BakingMoneyLinearV2:api(),actionPlanExecutionMode:'with',manualExecutionCalculationState:'outdated',
    actionPlanDetailTitleEl:new Element(),actionPlanDetailStatusEl:new Element(),actionPlanDetailContentEl:new Element(),
    showActionPlanDetailView:()=>opened++};
  vm.createContext(context);vm.runInContext(render,context);
  context.renderActionPlanDetail({symbol:'TEST',linear_model_version:'linear_v2_2026_12_16',allocation_status:'ready',
    action:'Add',executable_action_amount:987654,suggested_share_count:123456,allocation_details:{}});
  assert.equal(opened,1);
  const detail=text(context.actionPlanDetailContentEl);
  assert.doesNotMatch(detail,/987654|123456/);assert.match(detail,/Outdated|refresh/i);
});

test('Core and Potential sorting uses displayed additive support and keeps missing values unavailable',()=>{
  const source=fs.readFileSync('static/app.js','utf8');
  const start=source.indexOf('function getActionPlanNumericSortValue('),end=source.indexOf('\nfunction ',start+1);
  const context={};vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('const formatNumber ='), source.indexOf('function parseDateValue(')),context);
  vm.runInContext(source.slice(start,end),context);
  const sort=context.getActionPlanNumericSortValue;
  const item={linear_model_version:'linear_v2_2026_12_16',core_confidence_diff:null,potential_confidence_diff:null,
    allocation_details:{inputs:{core_net_support:-1.25,potential_net_support:2.5}}};
  assert.equal(sort(item,'core_confidence_diff'),-1.25);
  assert.equal(sort(item,'potential_confidence_diff'),2.5);
  item.allocation_details.inputs.potential_net_support=null;
  assert.equal(sort(item,'potential_confidence_diff'),null);
  assert.equal(sort({core_confidence_diff:1.75},'core_confidence_diff'),1.75);
  const headers={Core:new Element(),Potential:new Element()};
  const table={querySelector:selector=>headers[selector.includes('potential')?'Potential':'Core']};
  api().updateSupportHeaders(table,true);
  assert.equal(headers.Core.textContent,'Core Net support');
  assert.equal(headers.Potential.textContent,'Potential Net support');
  api().updateSupportHeaders(table,false);
  assert.equal(headers.Core.textContent,'Core Confidence');
});

test('v2 details identify original price, rubric and effective scenario source',()=>{
  const root=new Element();api().renderExplanation(root,{analysis_version_id:42,allocation_price_basis:120,
    analysis_price_basis:100,score_methodology:'five_year_outcome_v2_2026_12_07',effective_scenario_source:'internal_scenarios',
    allocation_details:{stale_overlay_internal_fallback:true}});
  const s=text(root);assert.match(s,/Original analysis-price basis/);assert.match(s,/100/);
  assert.match(s,/five_year_outcome_v2_2026_12_07/);assert.match(s,/internal_scenarios/);assert.match(s,/fallback/i);
});
