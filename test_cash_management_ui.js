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

test('cash-equivalent blockers remain visible in ordinary summaries without a separate area', () => {
  const context = { escapeHtml, formatCurrencyValue:String, formatPercent:String, formatNumber:String };
  vm.createContext(context);
  vm.runInContext(['renderLinearActionPlanCommonSummary', 'renderActionPlanSummaryCards',
    'renderManualReservationSummary', 'renderManualPlanSummary'].map(functionSource).join('\n'), context);
  for (const reason of ['Short cash-equivalent positions require manual review.',
    'Verified account cash and allocation data are required for cash management.',
    'Cash-equivalent funding shortfall: $500.00. Stock buys still require settled funds.',
    'Price refresh required', '<untrusted warning>']) {
    const summary = { cash_management: { symbols:['SGOV'], destination:'SGOV', status:'hold', reason } };
    for (const html of [context.renderActionPlanSummaryCards(summary, 'Linear Allocation'),
      context.renderManualPlanSummary(summary)]) {
      assert.ok(html.includes(escapeHtml(reason)), reason);
      assert.match(html, /<p class="status warning">SGOV:/);
      assert.doesNotMatch(html, /<section|cash-management-summary|<untrusted warning>/);
      if (reason === 'Price refresh required') {
        assert.match(html, /Refresh Trigger Prices/);
        assert.match(html, /selected account/);
        assert.match(html, /Update Current Prices with normal TWS/);
      }
    }
  }
  const disabled = context.renderLinearActionPlanCommonSummary({cash_management:{
    symbols:[], status:'disabled', reason:'Treatment is disabled.'}});
  assert.doesNotMatch(disabled, /Treatment is disabled/);
});

test('a price-blocked cash equivalent stays visible with Add or All while stock filtering is preserved', () => {
  const rows = [
    {symbol:'WAITING', recommended_action:'Add', suggested_share_count:0, executable_action_amount:0},
    {symbol:'SGOV', row_kind:'cash_management', recommended_action:'Add', action:'Watch',
      allocation_execution_blocked:true, funding_status:'Price refresh required',
      target_gap_amount:10572.175, suggested_share_count:0, executable_action_amount:0},
  ];
  let selected = new Set(['add']);
  const context = {latestActionPlanPayload:{}, actionPlanExecutionMode:'with',
    manualExecutionCalculationState:'current', actionPlanShowNonExecutableRecommendations:false,
    getDisplayedLinearActionPlanItems:()=>rows,
    getSelectedActionPlanRatings:()=>new Set(['all']), RATING_FILTER_OPTIONS:['all'],
    getSelectedActionPlanActions:()=>selected, ACTION_PLAN_ACTION_FILTER_OPTIONS:['add','trim','hold'],
    getActionPlanActionFilterKey:action=>action.toLowerCase()};
  vm.createContext(context);
  vm.runInContext(['isUnderlyingTradeRecommendation','hasCurrentExecutableManualAction',
    'getTriggerAwareVisibleRows','getFilteredLinearActionPlanItems'].map(functionSource).join('\n'), context);
  for (const state of ['current','outdated']) {
    context.manualExecutionCalculationState = state;
    for (const actions of [['add'], ['add','trim','hold']]) {
      selected = new Set(actions);
      assert.deepEqual(Array.from(context.getFilteredLinearActionPlanItems(), item=>item.symbol), ['SGOV']);
    }
  }
  selected = new Set(['trim']);
  assert.equal(context.getFilteredLinearActionPlanItems().length, 0);
  assert.equal(rows[1].executable_action_amount, 0);
  assert.equal(rows[1].suggested_share_count, 0);
});

test('SGOV quote refresh targets the selected account and explains an offline TWS failure before a successful retry', async () => {
  const calls = [];
  let offline = true;
  const context = {isPortfolioAccountSelectionRequired:()=>false,
    selectedPortfolioAccountId:'A', actionPlanQuoteRequestId:0, latestActionPlanPayload:{},
    getDisplayedLinearActionPlanItems:()=>[
      {symbol:'SGOV', row_kind:'cash_management', recommended_action:'Add', executable_action_amount:0},
      {symbol:'STOCK', recommended_action:'Hold'},
    ], manualTriggerDetailEl:null, actionPlanQuoteStatusEl:{}, actionPlanRefreshTriggerPricesBtn:{},
    actionPlanDetailViewEl:{classList:{contains:()=>true}},
    withSelectedPortfolioAccount:path=>path+'?account_id=A', loadActionPlan:async()=>true,
    fetch:async(path,options)=>{
      calls.push({path,body:JSON.parse(options.body)});
      return {ok:!offline, json:async()=>({results:[{symbol:'SGOV',status:offline?'tws_unavailable':'updated'}]})};
    }};
  vm.createContext(context);
  vm.runInContext(functionSource('getActionPlanQuoteRefreshFailureReason')+'\nasync '+functionSource('refreshTriggerPrices'), context);
  await context.refreshTriggerPrices();
  assert.deepEqual(calls, [{path:'/api/manual-execution-quotes/refresh?account_id=A',body:{symbols:['SGOV']}}]);
  assert.equal(context.actionPlanQuoteStatusEl.className, 'status warning');
  assert.match(context.actionPlanQuoteStatusEl.textContent, /TWS.*selected account/);
  assert.match(context.actionPlanQuoteStatusEl.textContent, /connection/);
  assert.doesNotMatch(context.actionPlanQuoteStatusEl.textContent, /tws_unavailable/);
  assert.equal(context.actionPlanRefreshTriggerPricesBtn.disabled, false);
  offline = false;
  await context.refreshTriggerPrices();
  assert.equal(context.actionPlanQuoteStatusEl.className, 'status success');
  assert.match(context.actionPlanQuoteStatusEl.textContent, /1 price refreshed\. 0 refresh failures/);
  assert.doesNotMatch(context.actionPlanQuoteStatusEl.textContent, /unavailable/);
});

test('normal price refresh reports cash-equivalent successes and failures explicitly', async () => {
  let cash = {updated:['SGOV'],unavailable:[]};
  const context = {analysisStatusEl:{},analysisRefreshPricesBtn:{},
    fetch:async()=>({ok:true,json:async()=>({updated:1,analysis:[],cash_equivalent_prices:cash})}),
    shouldRetryTwsAnalysisPriceRefresh:()=>false,enrichAnalysisWithPortfolioStatus:items=>items,
    updateAnalysisSortHeaderState:()=>{},renderAnalysisList:()=>{},analysisTable:{classList:{toggle:()=>{}}},
    formatSkippedPriceSymbols:()=>'',logFallbackPriceDetails:()=>{}};
  vm.createContext(context);
  vm.runInContext('async '+functionSource('refreshAnalysisPrices'),context);
  await context.refreshAnalysisPrices();
  assert.match(context.analysisStatusEl.textContent,/cash-equivalent prices updated: SGOV/);
  assert.equal(context.analysisRefreshPricesBtn.disabled,false);
  cash = {updated:[],unavailable:['SGOV']};
  await context.refreshAnalysisPrices();
  assert.match(context.analysisStatusEl.textContent,/no new cash-equivalent price: SGOV/);
  assert.doesNotMatch(context.analysisStatusEl.textContent,/cash-equivalent prices updated/);
});

test('normal allocation table retains unavailable owned SGOV value in both trigger modes', () => {
  let html = '';
  const body = {innerHTML:'', appendChild:row=>{html=row.innerHTML;}, querySelectorAll:()=>[]};
  const item = {symbol:'SGOV', row_kind:'cash_management', action:'Hold', recommended_action:'Hold',
    current_position_market_value:null, current_price:null, funding_status:'Price refresh required',
    suggested_share_count:0, action_amount_label:'-', allocation_execution_blocked:true};
  const context = {actionPlanExecutionMode:'with', manualExecutionCalculationState:'current',
    latestActionPlanPayload:{}, document:{createElement:()=>({innerHTML:''}), getElementById:()=>null},
    window:{ActionPlanSorting:{getLinearCagrValue:()=>null}},
    getDisplayedLinearActionPlanItems:()=>[item], getFilteredLinearActionPlanItems:()=>[item],
    sortLinearActionPlanItems:rows=>rows, actionPlanLinearActionsTableBody:body,
    actionPlanLinearDetailTableBody:null, getActionPlanPriceDisplay:()=>({price:'N/A', title:''}),
    formatSuggestedShareCount:row=>String(row.suggested_share_count), escapeHtml,
    formatLinearReleaseDate:()=>'-', renderLinearReleaseDateWarning:()=>'',
    formatLinearCagrPercent:()=>'-', formatCoreConfidenceDisplay:()=>'-',
    formatPotentialConfidenceDisplay:()=>'-', formatLinearMomentum:()=>'-', hasLinearTargetCap:()=>false};
  vm.createContext(context);
  // Use the real formatters so null cannot be accidentally coerced to zero by the test.
  vm.runInContext(source.slice(source.indexOf('const formatNumber ='), source.indexOf('const formatConfidencePair ='))
    + '\n' + ['getLinearActionTableExecutionDisplay', 'renderLinearAllocationRows'].map(functionSource).join('\n'), context);
  for (const mode of ['with','without']) {
    context.actionPlanExecutionMode = mode;
    context.renderLinearAllocationRows();
    assert.match(html, /class="market-value-cell">N\/A<\/td>/);
    assert.match(html, /class="funding-cell">Price refresh required<\/td>/);
    item.current_position_market_value = 0;
    context.renderLinearAllocationRows();
    assert.match(html, /class="market-value-cell">0 USD<\/td>/);
    item.current_position_market_value = null;
  }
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
