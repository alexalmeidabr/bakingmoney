const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/app.js', 'utf8');

function functionSource(name) {
  const start = source.indexOf(`function ${name}(`);
  const end = source.indexOf('\nfunction ', start + 1);
  return source.slice(start, end);
}

function harness() {
  const context = vm.createContext({
    window: { ActionPlanSorting: require('./static/action_plan_sorting.js') },
    analysisSort: { key: 'core_confidence_diff', direction: 'asc' },
  });
  vm.runInContext(source.slice(source.indexOf('const formatNumber ='), source.indexOf('function parseDateValue(')), context);
  vm.runInContext(source.slice(source.indexOf('function compareValues('), source.indexOf('function updateSortHeaderState(')), context);
  vm.runInContext(functionSource('getActionPlanNumericSortValue'), context);
  return context;
}

function v2(symbol, core, potential) {
  return {
    symbol, score_methodology: 'five_year_outcome_v2_2026_12_07',
    linear_model_version: 'linear_v2_2026_12_16',
    core_confidence_diff: null, core_bullish_confidence: null, core_bearish_confidence: null,
    potential_confidence_diff: null, potential_bullish_confidence: null, potential_bearish_confidence: null,
    support_preview: {
      groups: {
        'Core Driver Bullish': { support_points: core == null ? null : core + 2 },
        'Core Driver Bearish': { support_points: core == null ? null : 2 },
        'Potential Driver Bullish': { support_points: potential == null ? null : potential + 2 },
        'Potential Driver Bearish': { support_points: potential == null ? null : 2 },
      },
      net_support: { 'Core Driver': core, 'Potential Driver': potential },
    },
  };
}

test('Analysis orders the displayed v2 net support numerically in both directions, missing last', () => {
  const context = harness();
  context.items = [v2('HIGH', 12, -1), v2('MISSING', null, null), v2('LOW', -1, 12), v2('ZERO', 0, 0)];
  for (const [key, ascending, descending] of [
    ['core_confidence_diff', ['LOW', 'ZERO', 'HIGH', 'MISSING'], ['HIGH', 'ZERO', 'LOW', 'MISSING']],
    ['potential_confidence_diff', ['HIGH', 'ZERO', 'LOW', 'MISSING'], ['LOW', 'ZERO', 'HIGH', 'MISSING']],
  ]) {
    context.analysisSort.key = key;
    for (const [direction, expected] of [['asc', ascending], ['desc', descending]]) {
      context.analysisSort.direction = direction;
      assert.deepEqual(Array.from(vm.runInContext('sortAnalysis(items).map(item => item.symbol)', context)), expected);
    }
  }
});

test('Action Plan sorting reads the same versioned support preview as Analysis', () => {
  const context = harness();
  const row = v2('TEST', -0.565, 0.34);
  assert.equal(context.getActionPlanNumericSortValue(row, 'core_confidence_diff'), -0.565);
  assert.equal(context.getActionPlanNumericSortValue(row, 'potential_confidence_diff'), 0.34);
  row.support_preview.net_support['Potential Driver'] = null;
  assert.equal(context.getActionPlanNumericSortValue(row, 'potential_confidence_diff'), null);
});

test('unavailable v2 support never falls back to stale legacy confidence or a zero allocation adjustment', () => {
  const context = harness();
  context.row = v2('MISSING', null, null);
  Object.assign(context.row, {core_confidence_diff: 8, potential_confidence_diff: 9,
    allocation_details: {inputs: {core_net_support: 4, potential_net_support: 0}}});
  assert.equal(vm.runInContext('formatCoreConfidenceDisplay(row)', context), 'N/A');
  assert.equal(vm.runInContext('formatPotentialConfidenceDisplay(row)', context), 'N/A');
  assert.equal(context.getActionPlanNumericSortValue(context.row, 'core_confidence_diff'), null);
  assert.equal(context.getActionPlanNumericSortValue(context.row, 'potential_confidence_diff'), null);
});

test('legacy sorting derives missing differences from the displayed confidence pair without coercing null to zero', () => {
  const context = harness();
  context.items = [
    {symbol: 'HIGH', bullish_confidence: 8, bearish_confidence: 2},
    {symbol: 'MISSING', core_confidence_diff: null, potential_confidence_diff: null},
    {symbol: 'LOW', core_bullish_confidence: 2, core_bearish_confidence: 5},
  ];
  assert.deepEqual(Array.from(vm.runInContext('sortAnalysis(items).map(item => item.symbol)', context)), ['LOW', 'HIGH', 'MISSING']);
  assert.equal(context.getActionPlanNumericSortValue(context.items[1], 'core_confidence_diff'), null);
  assert.equal(context.getActionPlanNumericSortValue(context.items[1], 'potential_confidence_diff'), null);
});

test('Action Plan and Simulator tables render support even without the optional Linear v2 detail module', () => {
  for (const mode of ['without', 'with']) {
    const context = harness();
    const body = () => ({innerHTML: '', children: [], appendChild(row) {this.children.push(row);}, querySelectorAll() {return [];}});
    const main = body(), detail = body();
    const row = v2('TEST', -0.565, 0.34);
    Object.assign(context, {
      document: {createElement: () => ({innerHTML: '', querySelector() {return {textContent: ''};}}), getElementById: () => null},
      actionPlanExecutionMode: mode, manualExecutionCalculationState: 'current', latestActionPlanPayload: {},
      actionPlanLinearActionsTableBody: main, actionPlanLinearDetailTableBody: detail,
      getDisplayedLinearActionPlanItems: () => [row], getFilteredLinearActionPlanItems: () => [row],
      sortLinearActionPlanItems: rows => rows, sortLinearActionPlanDetailItems: rows => rows,
      escapeHtml: String, formatLinearReleaseDate: () => '-', renderLinearReleaseDateWarning: () => '',
      getActionPlanPriceDisplay: () => ({price: '100'}), getLinearActionTableExecutionDisplay: () => ({shares: '-', actionAmount: '-', funding: '-'}),
      formatSuggestedShareCount: () => '-', formatLinearCagrPercent: () => '-', formatLinearMomentum: () => '-',
      hasLinearTargetCap: () => false,
    });
    vm.runInContext(functionSource('renderLinearAllocationRows'), context);
    context.renderLinearAllocationRows();
    assert.match(main.children[0].innerHTML, /class="core-confidence-cell">-0\.56 \(/);
    assert.match(main.children[0].innerHTML, /class="potential-confidence-cell">\+0\.34 \(/);
    assert.match(detail.children[0].innerHTML, />-0\.56 \(/);
    assert.match(detail.children[0].innerHTML, />\+0\.34 \(/);
  }
});
