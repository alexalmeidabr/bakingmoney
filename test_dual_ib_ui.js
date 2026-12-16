const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const app = fs.readFileSync('static/app.js', 'utf8');
const index = fs.readFileSync('static/index.html', 'utf8');

test('discovery has a separate control from selected account refresh', () => {
  assert.match(index, /id="ib-discover-refresh-btn"/);
  assert.match(app, /fetch\('\/api\/ib-connections\/refresh',\s*\{\s*method: 'POST'/);
});

test('an old positions response cannot replace a newly selected account', async () => {
  const start = app.indexOf('async function loadPositions(');
  const end = app.indexOf('\nasync function loadAnalysis(', start);
  const source = app.slice(start, end);
  let release;
  const request = new Promise(resolve => { release = resolve; });
  const writes = [];
  const element = () => ({ textContent: '', className: '', disabled: false, classList: { add() {}, remove() {} } });
  const context = vm.createContext({
    selectedPortfolioAccountId: 'live-account', positionsRequestId: 0,
    positionsStatusEl: element(), positionsTable: element(), refreshBtn: element(), positionsTableBody: element(),
    isPortfolioAccountSelectionRequired: () => false, withSelectedPortfolioAccount: url => url,
    fetch: () => request, renderPositionsPortfolioSummary: value => writes.push(value),
    saveCachedPositions: value => writes.push(value), renderPositions: () => writes.push('render'),
    updateSortHeaderState() {}, console, loadPortfolioAccounts: async () => {},
    shouldRetryTwsPositionsRefresh: () => false, isPortfolioAccountBlockingError: () => false,
    latestPositions: [], createPortfolioApiError: () => new Error('failed'),
  });
  vm.runInContext(source, context);
  const pending = context.loadPositions();
  context.selectedPortfolioAccountId = 'paper-account';
  release({ ok: true, json: async () => ({ positions: [{ symbol: 'WRONG' }], portfolio_summary: { value: 100 } }) });
  await pending;
  assert.deepEqual(writes, []);
});

test('switching accounts during refresh restores the Refresh button for the new account', async () => {
  const start = app.indexOf('async function loadPositions(');
  const source = app.slice(start, app.indexOf('\nasync function loadAnalysis(', start));
  let release;
  const oldRequest = new Promise(resolve => { release = resolve; });
  let requests = 0;
  const element = () => ({ textContent: '', className: '', disabled: false, classList: { add() {}, remove() {} } });
  const context = vm.createContext({
    selectedPortfolioAccountId: 'live-account', positionsRequestId: 0,
    positionsStatusEl: element(), positionsTable: element(), refreshBtn: element(), positionsTableBody: element(),
    isPortfolioAccountSelectionRequired: () => false, withSelectedPortfolioAccount: url => url,
    fetch: () => ++requests === 1 ? oldRequest : Promise.resolve({ ok: true, json: async () => ({ positions: [] }) }),
    renderPositionsPortfolioSummary() {}, saveCachedPositions() {}, renderPositions() {}, updateSortHeaderState() {},
    console, loadPortfolioAccounts: async () => {}, shouldRetryTwsPositionsRefresh: () => false,
    isPortfolioAccountBlockingError: () => false, latestPositions: [], createPortfolioApiError: () => new Error('failed'),
  });
  vm.runInContext(source, context);
  const pending = context.loadPositions({ refresh: true });
  assert.equal(context.refreshBtn.disabled, true);
  context.selectedPortfolioAccountId = 'paper-account';
  await context.loadPositions();
  const disabledForNewAccount = context.refreshBtn.disabled;
  release({ ok: true, json: async () => ({ positions: [] }) });
  await pending;
  assert.equal(disabledForNewAccount, false);
  assert.equal(context.refreshBtn.disabled, false);
});

test('switching accounts during retry delay never submits a refresh for the new account', async () => {
  const start = app.indexOf('async function loadPositions(');
  const source = app.slice(start, app.indexOf('\nasync function loadAnalysis(', start));
  let releaseDelay;
  let enteredDelay;
  const delayEntered = new Promise(resolve => { enteredDelay = resolve; });
  const urls = [];
  const element = () => ({ textContent: '', className: '', disabled: false, classList: { add() {}, remove() {} } });
  const context = vm.createContext({
    selectedPortfolioAccountId: 'live-account', positionsRequestId: 0,
    positionsStatusEl: element(), positionsTable: element(), refreshBtn: element(), positionsTableBody: element(),
    isPortfolioAccountSelectionRequired: () => false,
    withSelectedPortfolioAccount: url => `${url}&account_id=${context.selectedPortfolioAccountId}`,
    fetch: async url => { urls.push(url); return { ok: true, json: async () => ({ positions: [], data_source: 'cached' }) }; },
    delay: () => { enteredDelay(); return new Promise(resolve => { releaseDelay = resolve; }); },
    renderPositionsPortfolioSummary() {}, saveCachedPositions() {}, renderPositions() {}, updateSortHeaderState() {},
    console, loadPortfolioAccounts: async () => {}, shouldRetryTwsPositionsRefresh: () => true,
    isPortfolioAccountBlockingError: () => false, latestPositions: [], createPortfolioApiError: () => new Error('failed'),
  });
  vm.runInContext(source, context);
  const pending = context.loadPositions({ refresh: true });
  await delayEntered;
  context.selectedPortfolioAccountId = 'paper-account';
  releaseDelay();
  await pending;
  assert.deepEqual(urls, ['/api/positions?refresh=1&account_id=live-account']);
});
