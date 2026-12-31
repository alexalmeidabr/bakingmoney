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
  const s=text(root);assert.match(s,/Original Analysis-Price Basis/);assert.match(s,/100/);
  assert.match(s,/five_year_outcome_v2_2026_12_07/);assert.match(s,/internal_scenarios/);assert.match(s,/fallback/i);
});

const descendants = root => root.children.flatMap(n=>[n,...descendants(n)]);
const metricValues = root => descendants(root).filter(n=>n.tagName==='dl').flatMap(dl=>dl.children)
  .filter(n=>n.children[0]?.tagName==='dt').map(n=>[n.children[0].textContent,n.children[1].textContent]);

test('v2 details restore styled sections, metric cards and grouped score rows with correct units',()=>{
  const root=new Element();api().renderExplanation(root,{
    symbol:'TEST',company_name:'Example Company',action:'Add',rating:'Buy',
    current_price:12.57,expected_price:28.505519,upside:126.77,expected_cagr:17.792797,
    executable_action_amount:1257,suggested_share_count:100,current_position_weight:2,
    current_position_market_value:2000,total_portfolio_value:100000,target_gap_amount:1500,
    target_weight_low:3.15,target_weight_mid:3.5,target_weight_high:3.85,
    linear_allocation_score:.713903,linear_min_score_threshold:.3,
    allocation_details:{potential_status:'available',settings:{expected_weight:.4,potential_weight:.05},
      inputs:{expected_cagr_pct:17.792797,bear_low_loss_fraction:.408115,potential_net_support:-.5},
      components:{expected_price_cagr:.62657,potential_net_adjustment:-.25},
      contributions:{expected_price_cagr:.250628,potential_net_adjustment:-.0125},
      gates:[{name:'Return above reserve hurdle',passed:true,value:17.792797,threshold:5.7}]},
  });
  assert.deepEqual(root.children.map(n=>n.children[0].textContent),[
    'Linear Score Calculation','Action Summary','Position vs Target Band',
    'Target Band Calculation','Guardrails','Scenario and Price Context',
  ]);
  const lists=descendants(root).filter(n=>n.tagName==='dl');
  assert(lists.length>6);assert(lists.every(dl=>dl.className.includes('action-detail-metrics')));
  assert(lists.every(dl=>dl.children.every(n=>n.className==='detail-metric-card')));
  const rows=descendants(root).find(n=>n.tagName==='tbody').children;
  assert.equal(rows.length,5);
  const pairs=metricValues(root);
  const find=key=>pairs.find(([label])=>label===key)?.[1];
  assert.equal(find('Current Price'),'$12.57');assert.equal(find('Action Amount'),'$1,257.00');
  assert.equal(find('Expected CAGR'),'17.79%');assert.equal(rows[0].children[3].textContent,'40.00%');
  assert.equal(rows[4].children[3].textContent,'5.00%');
  assert.match(text(rows[4]),/Potential Net support: -0.50/);assert.equal(find('Bear-Low Loss'),'40.81%');
  assert.equal(find('Target Mid'),'3.50%');assert.equal(find('Target Market Value'),'$3,500.00');
  assert.equal(find('Linear Score'),'0.7139');
  assert.equal(rows[4].children[4].textContent,'-0.0125');
  const metadata=descendants(root).find(n=>n.tagName==='details');
  assert(metadata);assert.equal(metadata.open,undefined);
});

test('missing numeric values remain unavailable while valid zero values retain their units',()=>{
  const root=new Element();api().renderExplanation(root,{
    allocation_status:'pending_data',current_price:NaN,executable_action_amount:null,
    suggested_share_count:null,target_weight_mid:null,target_weight_low:null,target_weight_high:null,
    linear_allocation_score:null,allocation_details:{potential_status:'unavailable',
      inputs:{core_net_support:0,potential_net_support:0},contributions:{potential_net_adjustment:0}},
  });
  const pairs=metricValues(root),find=key=>pairs.find(([k])=>k===key)?.[1];
  assert.equal(find('Current Price'),'N/A');assert.equal(find('Action Amount'),'N/A');
  assert.equal(find('Action Shares Amount'),'N/A');assert.equal(find('Target Mid'),'N/A');
  assert.equal(find('Target Market Value'),'N/A');assert.equal(find('Linear Score'),'N/A');
  assert.match(text(root),/Core Net support: \+0.00/);assert.match(text(root),/Potential Net support: Unavailable/);
  const rows=descendants(root).find(n=>n.tagName==='tbody').children;
  assert.equal(rows[4].children[4].textContent,'0.0000');
});

test('score walkthrough substitutes saved ranges and shows weighted contributions and the final sum',()=>{
  const root=new Element();api().renderExplanation(root,{linear_allocation_score:.755,
    linear_allocation_score_input:.455,allocation_details:{eligible:true,potential_status:'available',
      settings:{reserve_benchmark_yield_pct:4,min_equity_excess_cagr_pct:2,expected_full_cagr:26,
        base_min_cagr:0,base_full_cagr:20,core_min:-3,core_full:3,bear_full_loss_pct:80,potential_full:2,
        expected_weight:.4,base_weight:.2,core_weight:.25,downside_weight:.1,potential_weight:.05},
      inputs:{expected_cagr_pct:22,base_cagr_pct:30,core_net_support:1.8,bear_loss_pct:20,potential_net_support:-.8},
      components:{expected_price_cagr:.8,base_price_cagr:1,core_net_support:.8,bear_resilience:.75,potential_net_adjustment:-.4},
      contributions:{expected_price_cagr:.32,base_price_cagr:.2,core_net_support:.2,bear_resilience:.075,potential_net_adjustment:-.02}}});
  const s=text(root);
  assert.match(s,/\(22.00 − 6.00\) ÷ \(26.00 − 6.00\)/);
  assert.match(s,/\(30.00 − 0.00\) ÷ \(20.00 − 0.00\)/);
  assert.match(s,/\(1.80 − \(-3.00\)\) ÷ \(3.00 − \(-3.00\)\)/);
  assert.match(s,/1 − limit\(20.00 ÷ 80.00, 0, 1\)/);
  assert.match(s,/\(-0.80\) ÷ 2.00/);
  assert.match(s,/limit\(limit\(0.3200 \+ 0.2000 \+ 0.2000 \+ 0.0750 − 0.0200, 0, 1\) × 1\.0000, 0, 1\) = 0\.7550/);
  assert.match(s,/Score Above Minimum 0.4550/);
  assert.equal(root.children[0].children[0].textContent,'Linear Score Calculation');
});

test('updated entry page requests new score renderer and styles instead of cached unversioned assets',()=>{
  const html=fs.readFileSync('static/index.html','utf8');
  assert.match(html,/src="\/static\/linear_v2\.js\?v=frontier-allocation-independent-20261217"/);
  assert.match(html,/href="\/static\/styles\.css\?v=[^"\s]+"/);
});
