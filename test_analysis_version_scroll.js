const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync('static/app.js', 'utf8');

function section(start, end) {
  const first = source.indexOf(start);
  const last = source.indexOf(end, first);
  assert.ok(first >= 0 && last > first, `Found ${start}`);
  return source.slice(first, last);
}

function classList(initiallyHidden = false) {
  let hidden = initiallyHidden;
  const calls = [];
  return {
    calls,
    contains: (name) => name === 'hidden' && hidden,
    add(name) { calls.push(`add ${name}`); if (name === 'hidden') hidden = true; },
    remove(name) { calls.push(`remove ${name}`); if (name === 'hidden') hidden = false; },
  };
}

test('same-company version navigation keeps the detail view mounted', async () => {
  const calls = [];
  const context = vm.createContext({
    navigationRenderGeneration: 0,
    browserNavigationController: {
      currentScreen: () => ({ view: 'analysis', detail: { kind: 'analysis', symbol: 'RBRK', versionId: '713' } }),
    },
    analysisDetailState: { symbol: 'RBRK' },
    analysisDetailView: { classList: classList() },
    setView: () => { calls.push('setView'); return true; },
    openAnalysisDetailForSymbol: async (symbol, options) => { calls.push({ symbol, options }); },
  });
  vm.runInContext(section('async function renderNavigationScreen(screen)', 'function navigationRequestCurrent'), context);

  await context.renderNavigationScreen({ view: 'analysis', detail: { kind: 'analysis', symbol: 'RBRK', versionId: '861' } });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].options.preserveAnalysisDetail, true);

  calls.length = 0;
  await context.renderNavigationScreen({ view: 'analysis', detail: { kind: 'analysis', symbol: 'NVDA', versionId: '852' } });
  assert.equal(calls[0], 'setView');
  assert.equal(calls[1].options.preserveAnalysisDetail, false);
});

test('same-company detail opening avoids the second view reset', async () => {
  const calls = [];
  const context = vm.createContext({
    setView: () => calls.push('setView'),
    loadAnalysisDetail: async (symbol, id) => calls.push([symbol, id]),
  });
  vm.runInContext(section('async function openAnalysisDetailForSymbol(symbol', 'async function openAnalysisDetailFromPositions'), context);
  await context.openAnalysisDetailForSymbol('RBRK', { versionId: 861, preserveAnalysisDetail: true });
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'RBRK');
  assert.equal(calls[0][1], 861);
});

test('version loading keeps summary and tab selection stable and restores the anchor', async () => {
  const summary = classList();
  const anchor = { top: 500, getBoundingClientRect() { return { top: this.top }; } };
  const scrolls = [];
  let resolveFetch;
  const context = vm.createContext({
    analysisDetailStatus: { textContent: '', className: '' },
    analysisSummary: { classList: summary },
    analysisListView: { classList: classList(true) },
    analysisDetailView: { classList: classList() },
    analysisDetailOrigin: 'analysis',
    updateAnalysisBackButton() {},
    isEditingVariables: false,
    activeAnalysisVariableCategory: 'Potential Driver',
    editableAnalysisVariables: null,
    isEditingBusinessModel: false,
    isEditingBusinessSummary: false,
    fetch: () => new Promise((resolve) => { resolveFetch = resolve; }),
    navigationRequestCurrent: () => true,
    hasExternalScenarioOverlay: () => false,
    renderAnalysisDetail: () => { anchor.top = 532; },
    document: { getElementById: () => anchor },
    window: { scrollBy: (x, y) => scrolls.push([x, y]) },
  });
  vm.runInContext(section('async function loadAnalysisDetail(symbol', 'function collectEditedVariables'), context);
  const pending = context.loadAnalysisDetail('RBRK', 861, { preserveAnalysisDetail: true });
  assert.equal(summary.calls.length, 0, 'summary stays visible during the request');
  resolveFetch({ ok: true, json: async () => ({ analysis: { symbol: 'RBRK', version: { id: 861 } } }) });
  await pending;
  assert.equal(context.activeAnalysisVariableCategory, 'Potential Driver');
  assert.equal(scrolls.length, 1);
  assert.equal(scrolls[0][0], 0);
  assert.equal(scrolls[0][1], 32);
});

test('failed version loads do not commit a different browser-history entry', async () => {
  const context = vm.createContext({
    navigationRenderGeneration: 0,
    browserNavigationController: {
      currentScreen: () => ({ view: 'analysis', detail: { kind: 'analysis', symbol: 'RBRK', versionId: '713' } }),
    },
    analysisDetailState: { symbol: 'RBRK' },
    analysisDetailView: { classList: classList() },
    setView: () => { throw new Error('The detail should stay mounted'); },
    openAnalysisDetailForSymbol: async () => false,
  });
  vm.runInContext(section('async function renderNavigationScreen(screen)', 'function navigationRequestCurrent'), context);
  const applied = await context.renderNavigationScreen({
    view: 'analysis', detail: { kind: 'analysis', symbol: 'RBRK', versionId: '861' },
  });
  assert.equal(applied, false);
});

test('detail loader reports API failures without hiding the previous version', async () => {
  const summary = classList();
  const context = vm.createContext({
    analysisDetailStatus: { textContent: '', className: '' },
    analysisSummary: { classList: summary },
    analysisListView: { classList: classList(true) },
    analysisDetailView: { classList: classList() },
    analysisDetailOrigin: 'analysis',
    updateAnalysisBackButton() {},
    isEditingVariables: false,
    activeAnalysisVariableCategory: 'Core Driver',
    editableAnalysisVariables: null,
    isEditingBusinessModel: false,
    isEditingBusinessSummary: false,
    fetch: async () => { throw new Error('Temporary API failure'); },
    navigationRequestCurrent: () => true,
  });
  vm.runInContext(section('async function loadAnalysisDetail(symbol', 'function collectEditedVariables'), context);
  assert.equal(await context.loadAnalysisDetail('RBRK', 861, { preserveAnalysisDetail: true }), false);
  assert.equal(summary.calls.length, 0);
  assert.match(context.analysisDetailStatus.textContent, /Temporary API failure/);
});
