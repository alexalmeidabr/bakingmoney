const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const app = fs.readFileSync('static/app.js', 'utf8');
const html = fs.readFileSync('static/index.html', 'utf8');

function functionSource(name) {
  const start = app.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `Missing ${name}`);
  const sourceStart = app.slice(start - 6, start) === 'async ' ? start - 6 : start;
  const body = app.indexOf('{', start);
  let depth = 0;
  for (let index = body; index < app.length; index += 1) {
    if (app[index] === '{') depth += 1;
    if (app[index] === '}') depth -= 1;
    if (depth === 0) return app.slice(sourceStart, index + 1);
  }
  throw new Error(`Unclosed function ${name}`);
}

function element(hidden = false) {
  const classes = new Set(hidden ? ['hidden'] : []);
  return {
    classList: {
      add: (value) => classes.add(value),
      remove: (value) => classes.delete(value),
      contains: (value) => classes.has(value),
      toggle: (value, enabled) => enabled ? classes.add(value) : classes.delete(value),
    },
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    appendChild(child) { child.parentElement = this; },
    innerHTML: '',
    textContent: '',
  };
}

function makeHarness() {
  let resolvePlan;
  const plan = new Promise((resolve) => { resolvePlan = resolve; });
  const originalParent = element();
  const detail = element(true);
  detail.parentElement = originalParent;
  const opened = [];
  let listShows = 0;
  let triggerDirty = false;
  let allowDiscard = true;
  const context = {
    analysisActionTabActive: false,
    analysisRatingTabActive: false,
    analysisActionTabRequestId: 0,
    analysisDetailState: { symbol: 'RBDT' },
    selectedPortfolioAccountId: 'ACCOUNT-1',
    navigationRenderGeneration: 4,
    simulatorActive: false,
    simulationTriggerDirty: () => false,
    discardSimulationEdits: () => true,
    manualTriggerDirty: () => triggerDirty,
    restoreManualTriggerBaseline: () => { triggerDirty = false; },
    window: { confirm: () => allowDiscard },
    analysisContentPanelEl: element(),
    analysisActionPanelEl: element(true),
    analysisRatingPanelEl: element(true),
    analysisDetailAnalysisTabEl: element(),
    analysisDetailActionTabEl: element(),
    analysisDetailRatingTabEl: element(),
    analysisActionWithTriggersBtn: element(),
    analysisActionWithoutTriggersBtn: element(),
    actionPlanExecutionMode: 'with',
    actionPlanDetailOriginalParent: originalParent,
    actionPlanDetailViewEl: detail,
    analysisActionDetailHostEl: element(),
    actionPlanDetailTitleEl: element(),
    actionPlanDetailStatusEl: element(),
    actionPlanDetailContentEl: element(),
    actionPlanStatusEl: element(),
    showActionPlanList() { listShows += 1; detail.classList.add('hidden'); },
    loadActionPlan: async () => plan,
    openActionPlanDetail: async (symbol, options) => opened.push({ symbol, options }),
  };
  const functions = ['updateAnalysisDetailTabs', 'confirmDiscardAnalysisTriggerEdits', 'closeAnalysisActionTab', 'openAnalysisActionTab', 'openAnalysisContentTab', 'openAnalysisRatingTab', 'prepareAnalysisRatingLoad']
    .map(functionSource).join('\n');
  const api = vm.runInNewContext(`${functions}\n({ updateAnalysisDetailTabs, closeAnalysisActionTab, openAnalysisActionTab, openAnalysisContentTab, openAnalysisRatingTab, prepareAnalysisRatingLoad })`, context);
  return { context, api, detail, originalParent, opened, resolvePlan,
    setDirty(value) { triggerDirty = value; }, setDiscardAllowed(value) { allowDiscard = value; },
    get triggerDirty() { return triggerDirty; }, get listShows() { return listShows; } };
}

test('Company Details action tab uses the existing Action Detail and restores it when closed', async () => {
  const h = makeHarness();
  const pending = h.api.openAnalysisActionTab();
  assert.equal(h.detail.parentElement, h.context.analysisActionDetailHostEl);
  assert.equal(h.context.analysisActionPanelEl.classList.contains('hidden'), false);
  assert.equal(h.context.analysisContentPanelEl.classList.contains('hidden'), true);
  h.resolvePlan(true);
  await pending;
  assert.deepEqual(h.opened.map((item) => item.symbol), ['RBDT']);
  assert.equal(h.opened[0].options.navigationGeneration, 4);
  assert.equal(h.context.analysisDetailActionTabEl.attributes['aria-selected'], 'true');

  h.api.closeAnalysisActionTab();
  assert.equal(h.detail.parentElement, h.originalParent);
  assert.equal(h.detail.classList.contains('hidden'), true);
  assert.equal(h.context.analysisContentPanelEl.classList.contains('hidden'), false);
  assert.equal(h.context.analysisDetailAnalysisTabEl.attributes['aria-selected'], 'true');
  assert.equal(h.listShows, 2);
});

test('A pending Action Plan request cannot open a detail after the tab closes', async () => {
  const h = makeHarness();
  const pending = h.api.openAnalysisActionTab();
  h.api.closeAnalysisActionTab();
  h.resolvePlan(true);
  await pending;
  assert.equal(h.opened.length, 0);
  assert.equal(h.detail.parentElement, h.originalParent);
});

test('Unsaved trigger values block tab exit until explicitly discarded', async () => {
  const h = makeHarness();
  const pending = h.api.openAnalysisActionTab();
  h.resolvePlan(true);
  await pending;
  h.setDirty(true);
  h.setDiscardAllowed(false);
  assert.equal(h.api.closeAnalysisActionTab(), false);
  assert.equal(h.context.analysisActionTabActive, true);
  assert.equal(h.detail.parentElement, h.context.analysisActionDetailHostEl);
  assert.equal(h.triggerDirty, true);

  h.setDiscardAllowed(true);
  assert.equal(h.api.closeAnalysisActionTab(), true);
  assert.equal(h.triggerDirty, false);
  assert.equal(h.detail.parentElement, h.originalParent);
});

test('Portfolio account change is cancelled when trigger edits are kept', async () => {
  const h = makeHarness();
  const pending = h.api.openAnalysisActionTab();
  h.resolvePlan(true);
  await pending;
  h.setDirty(true);
  h.setDiscardAllowed(false);
  let selectorRenders = 0;
  Object.assign(h.context, {
    isUpdatingPortfolioAccountSelect: false,
    portfolioAccountSelectEl: { value: 'ACCOUNT-2' },
    renderPortfolioAccountSelector() { selectorRenders += 1; },
  });
  const change = vm.runInNewContext(`${functionSource('handlePortfolioAccountChange')}; handlePortfolioAccountChange`, h.context);
  await change();
  assert.equal(h.context.selectedPortfolioAccountId, 'ACCOUNT-1');
  assert.equal(selectorRenders, 1);
  assert.equal(h.triggerDirty, true);
  assert.equal(h.detail.parentElement, h.context.analysisActionDetailHostEl);
});

test('A failed plan load stays in the tab and displays the actual error', async () => {
  const h = makeHarness();
  const pending = h.api.openAnalysisActionTab();
  h.context.actionPlanStatusEl.textContent = 'Select a portfolio account.';
  h.context.actionPlanStatusEl.className = 'status warning';
  h.resolvePlan(false);
  await pending;
  assert.equal(h.opened.length, 0);
  assert.equal(h.context.actionPlanDetailStatusEl.textContent, 'Select a portfolio account.');
  assert.equal(h.detail.classList.contains('hidden'), false);
});

test('Analysis and Action Plan tabs share one Action Detail and trigger editor', () => {
  assert.equal((html.match(/id="action-plan-detail-view"/g) || []).length, 1);
  assert.equal((html.match(/id="manual-trigger-detail"/g) || []).length, 1);
  assert.match(html, /id="analysis-action-panel"[\s\S]*id="analysis-action-detail-host"/);
  assert.match(app, /analysisActionDetailHostEl\.appendChild\(actionPlanDetailViewEl\)/);
});

test('Rating Criteria is a mutually exclusive tab and returning to Analysis restores its content', () => {
  const h=makeHarness();
  assert.equal(h.api.openAnalysisRatingTab(),true);
  assert.equal(h.context.analysisRatingPanelEl.classList.contains('hidden'),false);
  assert.equal(h.context.analysisContentPanelEl.classList.contains('hidden'),true);
  assert.equal(h.context.analysisActionPanelEl.classList.contains('hidden'),true);
  assert.equal(h.context.analysisDetailRatingTabEl.attributes['aria-selected'],'true');
  assert.equal(h.context.analysisDetailAnalysisTabEl.attributes['aria-selected'],'false');
  assert.equal(h.api.openAnalysisContentTab(),true);
  assert.equal(h.context.analysisRatingTabActive,false);
  assert.equal(h.context.analysisRatingPanelEl.classList.contains('hidden'),true);
  assert.equal(h.context.analysisContentPanelEl.classList.contains('hidden'),false);
});

test('switching a pending Action Plan request to Rating Criteria prevents its late completion reopening Action Plan', async () => {
  const h=makeHarness();
  h.api.openAnalysisRatingTab();
  const pending=h.api.openAnalysisActionTab();
  assert.equal(h.context.analysisRatingTabActive,false);
  assert.equal(h.context.analysisRatingPanelEl.classList.contains('hidden'),true);
  h.api.openAnalysisRatingTab();
  h.resolvePlan(true); await pending;
  assert.equal(h.opened.length,0);
  assert.equal(h.context.analysisRatingTabActive,true);
  assert.equal(h.context.analysisActionTabActive,false);
  assert.equal(h.detail.parentElement,h.originalParent);
});

test('unsaved Action Plan trigger guard also protects switching to Rating Criteria', async () => {
  const h=makeHarness();
  const pending=h.api.openAnalysisActionTab(); h.resolvePlan(true); await pending;
  h.setDirty(true); h.setDiscardAllowed(false);
  assert.equal(h.api.openAnalysisRatingTab(),false);
  assert.equal(h.context.analysisActionTabActive,true);
  assert.equal(h.context.analysisRatingTabActive,false);
  assert.equal(h.triggerDirty,true);
  h.setDiscardAllowed(true);
  assert.equal(h.api.openAnalysisRatingTab(),true);
  assert.equal(h.triggerDirty,false);
  assert.equal(h.context.analysisRatingTabActive,true);
});

test('loading another company clears old criteria and blocks access to old company state', () => {
  const h=makeHarness();
  h.context.analysisDetailState={symbol:'OLD'};
  const content={children:[{textContent:'OLD criteria'}],replaceChildren(){this.children=[];}};
  h.context.analysisRatingCriteriaContentEl=content;
  h.context.analysisRatingVersionEl={textContent:'OLD · Version 1'};
  h.api.prepareAnalysisRatingLoad('NEW');
  assert.equal(content.children.length,0);
  assert.equal(h.context.analysisDetailRatingTabEl.disabled,true);
  assert.equal(h.api.openAnalysisRatingTab(),false);
  assert.equal(h.context.analysisRatingTabActive,false);
  assert.match(h.context.analysisRatingVersionEl.textContent,/NEW/);
  assert.match(app,/renderAnalysisCompanyHeading\(symbol\);\s+prepareAnalysisRatingLoad\(symbol\);/);
  assert.match(functionSource('renderAnalysisRatingCriteria'),/analysisDetailRatingTabEl\.disabled = false/);
});
