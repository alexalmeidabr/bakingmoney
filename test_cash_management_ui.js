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

test('cash summary keeps stock funding separate and escapes symbols and warnings', () => {
  const context = { escapeHtml, formatCurrencyValue:value => '$'+value.toFixed(2) };
  vm.createContext(context);
  vm.runInContext(functionSource('renderCashManagementSummary'), context);
  const html = context.renderCashManagementSummary({symbols:['SGOV'], destination:'<SGOV>',
    buy_amount:15800, release_amount:0, raw_cash_after:128.92, reason:'<quote unavailable>'});
  assert.match(html, /Cash-equivalent purchase/);
  assert.match(html, /\$15800.00/);
  assert.match(html, /\$128.92/);
  assert.match(html, /&lt;SGOV&gt;/);
  assert.doesNotMatch(html, /<quote unavailable>|<SGOV>/);
  const stale = context.renderCashManagementSummary({symbols:['SGOV'],destination:'SGOV',
    buy_amount:15800,release_amount:0,raw_cash_after:128.92}, 'Outdated');
  assert.doesNotMatch(stale, /15800|128.92/);
  assert.equal(context.renderCashManagementSummary({symbols:[]}), '');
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
  assert.equal(context.actionPlanDetailTitleEl.textContent,'Cash Management: SGOV');
  assert.match(context.actionPlanDetailContentEl.innerHTML,/Park about \$15800/);
  assert.doesNotMatch(context.actionPlanDetailContentEl.innerHTML,/Scenario Context|Linear Score/);
  context.manualExecutionCalculationState = 'outdated';
  context.renderActionPlanDetail(item);
  assert.doesNotMatch(context.actionPlanDetailContentEl.innerHTML,/15800|Shares:158/);
  assert.match(context.actionPlanDetailContentEl.innerHTML,/Outdated/);
});
