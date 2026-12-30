const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/app.js', 'utf8');

function functionSource(name) {
  const start = source.indexOf(`function ${name}(`);
  const params = source.indexOf(')', start);
  const open = source.indexOf('{', params);
  let depth = 0;
  for (let i = open; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw Error(name);
}

const escapeHtml = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

test('Action Plan summary omits a separate Cash Management area', () => {
  const context = { escapeHtml, formatCurrencyValue:value => '$'+Number(value).toFixed(2),
    formatPercent:String,formatNumber:String };
  vm.createContext(context);
  vm.runInContext(functionSource('renderLinearActionPlanCommonSummary'), context);
  const html = context.renderLinearActionPlanCommonSummary({cash_management:{symbols:['SGOV'],destination:'SGOV',buy_amount:15800}});
  assert.match(html,/Available Buy Budget/);
  assert.doesNotMatch(html,/Cash Management|cash-management-summary|Cash-equivalent purchase|Projected uninvested cash/);
  assert.doesNotMatch(source,/function renderCashManagementSummary\(/);
});

test('rating filter retains cash management while action filtering still applies', () => {
  const rows = [{symbol:'A',rating:'Buy',action:'Add'},
    {symbol:'SGOV',rating:'Cash equivalent',action:'Add',row_kind:'cash_management'},
    {symbol:'B',rating:'Hold',action:'Hold'}];
  const context = { latestActionPlanPayload:{}, actionPlanExecutionMode:'without',
    getDisplayedLinearActionPlanItems:() => rows,
    getSelectedActionPlanRatings:() => new Set(['buy']),
    RATING_FILTER_OPTIONS:['buy','hold'], RATING_FILTER_LABEL_BY_KEY:{buy:'Buy',hold:'Hold'},
    getSelectedActionPlanActions:() => new Set(['add']),
    ACTION_PLAN_ACTION_FILTER_OPTIONS:['add','hold'], getActionPlanActionFilterKey:a=>a.toLowerCase() };
  vm.createContext(context);
  vm.runInContext(functionSource('getFilteredLinearActionPlanItems'), context);
  assert.deepEqual(Array.from(context.getFilteredLinearActionPlanItems(),r=>r.symbol), ['A','SGOV']);
  context.getSelectedActionPlanActions = () => new Set(['hold']);
  assert.equal(context.getFilteredLinearActionPlanItems().length, 0);
});

test('SGOV Hold appears with All actions in both modes and follows the ordinary Add filter', () => {
  const rows=[{symbol:'AAA',rating:'Buy',action:'Add',recommended_action:'Add',suggested_share_count:1,executable_action_amount:100},
    {symbol:'SGOV',row_kind:'cash_management',rating:'Cash equivalent',action:'Hold',recommended_action:'Hold',suggested_share_count:0,executable_action_amount:0}];
  const context={latestActionPlanPayload:{},actionPlanExecutionMode:'with',manualExecutionCalculationState:'current',
    actionPlanShowNonExecutableRecommendations:false,getDisplayedLinearActionPlanItems:()=>rows,
    getSelectedActionPlanRatings:()=>new Set(['all']),RATING_FILTER_OPTIONS:['all'],RATING_FILTER_LABEL_BY_KEY:{},
    getSelectedActionPlanActions:()=>new Set(['add','hold']),ACTION_PLAN_ACTION_FILTER_OPTIONS:['add','hold'],
    getActionPlanActionFilterKey:a=>a.toLowerCase()};
  vm.createContext(context);
  vm.runInContext(['isUnderlyingTradeRecommendation','hasCurrentExecutableManualAction','getTriggerAwareVisibleRows','getFilteredLinearActionPlanItems'].map(functionSource).join('\n'),context);
  for (const mode of ['with','without']) {
    context.actionPlanExecutionMode=mode;
    assert.deepEqual(Array.from(context.getFilteredLinearActionPlanItems(),r=>r.symbol),['AAA','SGOV']);
  }
  context.getSelectedActionPlanActions=()=>new Set(['add']);
  assert.deepEqual(Array.from(context.getFilteredLinearActionPlanItems(),r=>r.symbol),['AAA']);
});

test('cash detail has no stock-model explanation and hides outdated trade amounts', () => {
  const context = { actionPlanExecutionMode:'with', manualExecutionCalculationState:'current',
    actionPlanDetailTitleEl:{}, actionPlanDetailStatusEl:{}, actionPlanDetailContentEl:{},
    showActionPlanDetailView:()=>{}, escapeHtml, formatSuggestedShareCount:i=>String(i.suggested_share_count),
    formatCurrencyValue:String, renderActionPlanMetricList:rows=>rows.map(r=>r.join(':')).join('|') };
  vm.createContext(context);
  vm.runInContext(functionSource('renderActionPlanDetail'),context);
  const item = {symbol:'SGOV',row_kind:'cash_management',cash_management_action:'park',
    reason:'Residual cash',action_amount_label:'Park about $15800',suggested_share_count:158,
    funding_status:'Funded',current_position_market_value:0};
  context.renderActionPlanDetail(item);
  assert.equal(context.actionPlanDetailTitleEl.textContent,'Action Detail: SGOV');
  assert.match(context.actionPlanDetailContentEl.innerHTML,/Park about \$15800/);
  assert.doesNotMatch(context.actionPlanDetailContentEl.innerHTML,/Scenario Context|Linear Score/);
  context.manualExecutionCalculationState = 'outdated';
  context.renderActionPlanDetail(item);
  assert.doesNotMatch(context.actionPlanDetailContentEl.innerHTML,/15800|Shares:158/);
  assert.match(context.actionPlanDetailContentEl.innerHTML,/Outdated/);
});

test('opening cash-management detail never rebuilds an ignored trigger editor', async () => {
  for (const simulation of [false,true]) {
    let editorCalls=0;
    const cash={symbol:'SGOV',row_kind:'cash_management'};
    const context={navigationRenderGeneration:0,simulatorActive:simulation,
      simulationTriggerDirty:()=>false,isPortfolioAccountSelectionRequired:()=>false,
      selectedPortfolioAccountId:'A',actionPlanDetailRequestId:0,actionPlanExecutionMode:'with',
      latestActionPlanPayload:{},manualTriggerDetailEl:{innerHTML:'',replaceChildren(){this.innerHTML='';}},
      getDisplayedLinearActionPlanItems:()=>[cash],renderActionPlanDetail:()=>{},actionPlanDetailStatusEl:{},
      withSelectedPortfolioAccount:p=>p,
      fetch:async p=>({ok:true,status:200,json:async()=>p.includes('manual-execution')?{trigger:{buy_trigger_price:90}}:
        {action_detail:cash,manual_execution_detail:cash}}),
      renderManualTriggerDetail:()=>{editorCalls++;}};
    vm.createContext(context);
    vm.runInContext(functionSource('renderSelectedActionPlanDetail')+'\nasync '+functionSource('openActionPlanDetail'),context);
    await context.openActionPlanDetail('SGOV');
    assert.equal(editorCalls,0);
    assert.equal(context.manualTriggerDetailEl.innerHTML,'');
  }
});

test('opening ordinary stock detail retains the normal trigger editor', async () => {
  let editorCalls=0;
  const stock={symbol:'AAA',action:'Add'};
  const context={navigationRenderGeneration:0,simulatorActive:false,
    isPortfolioAccountSelectionRequired:()=>false,selectedPortfolioAccountId:'A',actionPlanDetailRequestId:0,
    actionPlanExecutionMode:'with',latestActionPlanPayload:{},manualTriggerDetailEl:{innerHTML:''},
    getDisplayedLinearActionPlanItems:()=>[stock],renderActionPlanDetail:()=>{},renderSelectedActionPlanDetail:()=>{},
    actionPlanDetailStatusEl:{},withSelectedPortfolioAccount:p=>p,
    fetch:async p=>({ok:true,status:200,json:async()=>p.includes('manual-execution')?{trigger:{buy_trigger_price:90}}:{action_detail:stock}}),
    renderManualTriggerDetail:(symbol,trigger)=>{editorCalls++;assert.equal(symbol,'AAA');assert.equal(trigger.buy_trigger_price,90);}};
  vm.createContext(context);
  vm.runInContext('async '+functionSource('openActionPlanDetail'),context);
  await context.openActionPlanDetail('AAA');
  assert.equal(editorCalls,1);
});
