const test = require('node:test');
const assert = require('node:assert/strict');
const {createPaperDashboard} = require('./static/paper_trading.js');

class Element {
  constructor() { this.children = []; this.events = {}; this.value = ''; this.disabled = false; this.checked = false; this.active = true; this.classList = {contains: () => this.active}; }
  appendChild(e) { this.children.push(e); return e; }
  replaceChildren() { this.children = []; }
  addEventListener(name, fn) { this.events[name] = fn; }
  setAttribute() {}
}
const response = data => ({ok: true, json: async () => data});
const status = (patch = {}) => ({control: {state: 'paused', account: 'DU123', settings: {schedule_mode: 'daily', interval_minutes: 30}, last_snapshot: {nav: 10000, observed_at: '2026-12-16T12:00:00Z'}}, permission: {allowed: true, configured: true, account: 'DU123', client_id: 21}, csrf_token: 'secret', cycles: [], orders: [], fills: [], events: [], total_orders: 0, ...patch});
function harness(fetcher) {
  const elements = new Map(), timers = new Map(); let timerId = 0;
  const document = {hidden: false, getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); }, createElement: () => new Element(), addEventListener() {}};
  const calls = [];
  const app = createPaperDashboard({document, fetch: async (...args) => { calls.push(args); return fetcher ? fetcher(...args) : response(status()); }, setTimeout(fn, ms) { timers.set(++timerId, {fn, ms}); return timerId; }, clearTimeout(id) { timers.delete(id); }, AbortController});
  return {app, document, elements, calls, timers, el: id => document.getElementById(id)};
}
const texts = e => [e.textContent || '', ...e.children.flatMap(texts)].join(' ');

test('manual run is available while paused only after exact confirmation and sends account', async () => {
  const h = harness(); await h.app.refresh();
  assert.equal(h.el('paper-run').disabled, true);
  await h.app.mutate('run');
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
  h.el('paper-account-confirm').value = 'DU123'; h.el('paper-account-confirm').events.input();
  assert.equal(h.el('paper-run').disabled, false);
  await h.app.mutate('run');
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(post[0], '/api/paper-trading/run');
  assert.deepEqual(JSON.parse(post[1].body), {account: 'DU123'});
  assert.equal(h.el('paper-account-confirm').value, '');
});

test('disabled execution explains environment permission without authorizing automatic trading', async () => {
  const data = status(); data.permission.allowed = false;
  const h = harness(() => response(data)); await h.app.refresh();
  assert.equal(h.el('paper-run').disabled, true);
  assert.match(h.el('paper-readiness').textContent, /IB_PAPER_TRADING_ALLOWED=true/);
  assert.match(h.el('paper-readiness').textContent, /Automatic paper trading is off/);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});

test('active one-off cycle disables starting another plan', async () => {
  const data = status(); data.control.state = 'manual'; data.control.last_cycle_id = 'cycle1';
  data.cycles = [{id: 'cycle1', state: 'active'}];
  const h = harness(() => response(data)); await h.app.refresh();
  h.el('paper-account-confirm').value = 'DU123'; h.el('paper-account-confirm').events.input();
  assert.equal(h.el('paper-run').disabled, true);
  assert.equal(h.el('paper-arm').disabled, true);
  await h.app.mutate('run');
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});

test('verified DUR paper account format supports exact local confirmation', async () => {
  const data = status(); data.control.account = data.permission.account = 'DUR12345';
  const h = harness(() => response(data)); await h.app.refresh();
  h.el('paper-account-confirm').value = 'DUR12345'; h.el('paper-account-confirm').events.input();
  assert.equal(h.el('paper-arm').disabled, false);
});

test('requires a current status token and exact account plus environment permission to arm', async () => {
  const h = harness();
  assert.equal(h.el('paper-arm').disabled, true);
  await h.app.refresh();
  assert.equal(h.el('paper-arm').disabled, true);
  h.el('paper-account-confirm').value = 'DU123 ';
  h.el('paper-account-confirm').events.input();
  assert.equal(h.el('paper-arm').disabled, true);
  h.el('paper-account-confirm').value = 'DU123';
  h.el('paper-account-confirm').events.input();
  assert.equal(h.el('paper-arm').disabled, false);
  await h.app.mutate('arm');
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(post[1].headers['X-Paper-Token'], 'secret');
  assert.deepEqual(JSON.parse(post[1].body), {account: 'DU123'});
});
test('missing token or disabled environment blocks every write including direct calls', async () => {
  for (const data of [status({csrf_token: undefined}), status({permission: {allowed: false, account: 'DU123'}})]) {
    const h = harness(() => response(data)); await h.app.refresh();
    h.el('paper-account-confirm').value = 'DU123';
    await h.app.mutate('arm'); await h.app.mutate('run');
    assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
  }
});
test('one in-flight mutation, no automatic retry, explicit uncertain outcome', async () => {
  let reject;
  const h = harness((url, opts) => opts.method === 'POST' ? new Promise((_, no) => { reject = no; }) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview'); await h.app.mutate('preview');
  reject(new Error('offline')); await pending;
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 1);
  assert.match(h.el('paper-message').textContent, /uncertain|unknown/i);
});
test('hiding aborts reads and ignores stale responses; visible polling is read-only', async () => {
  let resolve, signal;
  const h = harness((url, opts) => { signal = opts.signal; return new Promise(ok => { resolve = ok; }); });
  const pending = h.app.refresh();
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(signal.aborted, true);
  resolve(response(status())); await pending;
  assert.equal(h.el('paper-arm').disabled, true);
  assert.equal(h.timers.size, 0);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});
test('renders untrusted text safely and pages histories without executing trades', async () => {
  const hostile = '<img src=x onerror=alert(1)>';
  const h = harness(() => response(status({orders: [{symbol: hostile, state: 'uncertain'}], events: [{message: hostile}], total_orders: 101})));
  await h.app.refresh();
  assert.ok(texts(h.el('paper-history')).includes(hostile));
  await h.el('paper-next').events.click();
  assert.ok(h.calls.at(-1)[0].includes('offset=50'));
  assert.ok(h.calls.every(([, opts]) => opts.method !== 'POST'));
});
test('settings preserve dirty edits across polls and submit typed patch', async () => {
  const h = harness(); await h.app.refresh();
  const field = h.el('paper-setting-interval_minutes'); field.value = '60'; field.events.input();
  await h.app.refresh(); assert.equal(field.value, '60');
  await h.app.mutate('settings');
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(JSON.parse(post[1].body).settings.interval_minutes, 60);
});
test('account changes clear confirmation; failures disable writes and back off', async () => {
  let data = status(), fail = false;
  const h = harness(() => { if (fail) throw new Error('offline'); return response(data); });
  await h.app.refresh(); h.el('paper-account-confirm').value = 'DU123';
  data = status({permission: {allowed: true, account: 'DU456'}, control: {account: 'DU456', settings: {}}});
  await h.app.refresh(); assert.equal(h.el('paper-account-confirm').value, '');
  fail = true; await h.app.refresh();
  assert.equal(h.el('paper-preview').disabled, true);
  assert.ok([...h.timers.values()].some(t => t.ms >= 10000));
});
test('returning during an aborted command reloads current status after settlement', async () => {
  let finish;
  const h = harness((url, opts) => opts.method === 'POST' ? new Promise(ok => { finish = ok; }) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  h.document.hidden = true; h.app.syncVisibility();
  h.document.hidden = false; h.app.syncVisibility();
  finish(response({})); await pending;
  assert.equal(h.calls.filter(([, o]) => o.method === 'GET').length, 2);
  assert.equal(h.el('paper-preview').disabled, false);
});
test('navigation aborts pending read and reentry starts exactly one fresh read', async () => {
  let finish;
  const h = harness(() => new Promise(ok => { finish = ok; }));
  const pending = h.app.refresh();
  h.el('paper-trading').active = false; h.app.syncVisibility();
  finish(response(status())); await pending;
  h.el('paper-trading').active = true; h.app.syncVisibility(); h.app.syncVisibility();
  assert.equal(h.calls.length, 2);
  finish(response(status())); await Promise.resolve(); await Promise.resolve();
});
test('hung reads expire at ten seconds, abort, disable writes and back off', async () => {
  let hung = false, signal;
  const h = harness((url, opts) => { signal = opts.signal; return hung ? new Promise(() => {}) : response(status()); });
  await h.app.refresh(); hung = true;
  const pending = h.app.refresh();
  const deadline = [...h.timers.entries()].find(([, t]) => t.ms === 10000);
  assert.ok(deadline, 'read has a 10-second deadline');
  h.timers.delete(deadline[0]); deadline[1].fn();
  await pending;
  assert.equal(signal.aborted, true);
  assert.equal(h.el('paper-preview').disabled, true);
  assert.match(h.el('paper-message').textContent, /timed out/i);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [10000]);
});
test('mutation deadline gives unknown outcome and refreshes without retrying', async () => {
  let signal;
  const h = harness((url, opts) => {
    if (opts.method === 'POST') { signal = opts.signal; return new Promise(() => {}); }
    return response(status());
  });
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  const deadline = [...h.timers.entries()].find(([, t]) => t.ms === 20000);
  assert.ok(deadline, 'mutation has a 20-second deadline');
  h.timers.delete(deadline[0]); deadline[1].fn(); await pending;
  assert.equal(signal.aborted, true);
  assert.match(h.el('paper-message').textContent, /unknown|uncertain/i);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 1);
  assert.equal(h.calls.filter(([, o]) => o.method === 'GET').length, 2);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [5000]);
});
test('settle and hide clean deadlines; stale callbacks cannot abort a newer request', async () => {
  let finish;
  const h = harness(() => new Promise(ok => { finish = ok; }));
  const first = h.app.refresh();
  const oldDeadline = [...h.timers.values()].find(t => t.ms === 10000);
  assert.ok(oldDeadline);
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(h.timers.size, 0);
  await first;
  h.document.hidden = false;
  const second = h.app.refresh(), newerSignal = h.calls.at(-1)[1].signal;
  oldDeadline.fn();
  assert.equal(newerSignal.aborted, false);
  finish(response(status())); await second;
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [5000]);
});
test('server monitor status distinguishes running, stopped and unavailable', async () => {
  let monitor = true;
  const h = harness(() => response(status({monitor_running: monitor})));
  await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Server monitor: Running/);
  monitor = false; await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Server monitor: Stopped/);
  monitor = undefined; await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Server monitor: Unavailable/);
});
test('deadline also bounds hung response JSON parsing and ignores late old data', async () => {
  let resolveBody, first = true;
  const h = harness(() => {
    if (first) { first = false; return {ok: true, json: () => new Promise(ok => { resolveBody = ok; })}; }
    return response(status({control: {state: 'new-current-state', account: 'DU123', settings: {}}}));
  });
  const pending = h.app.refresh(); await Promise.resolve(); await Promise.resolve();
  const [id, deadline] = [...h.timers.entries()].find(([, t]) => t.ms === 10000);
  h.timers.delete(id); deadline.fn(); await pending;
  await h.app.refresh();
  resolveBody(status({control: {state: 'old-state', account: 'DU123', settings: {}}}));
  await Promise.resolve(); await Promise.resolve();
  assert.match(texts(h.el('paper-summary')), /new-current-state/);
  assert.doesNotMatch(texts(h.el('paper-summary')), /old-state/);
});
test('hiding a hung mutation clears its deadline and stale callback cannot abort reentry', async () => {
  let hungRead = false;
  const h = harness((url, opts) => opts.method === 'POST' || hungRead ? new Promise(() => {}) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  const oldDeadline = [...h.timers.values()].find(t => t.ms === 20000);
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(h.timers.size, 0); await pending;
  hungRead = true; h.document.hidden = false; h.app.syncVisibility();
  const currentSignal = h.calls.at(-1)[1].signal;
  oldDeadline.fn(); assert.equal(currentSignal.aborted, false);
  h.document.hidden = true; h.app.syncVisibility();
});
