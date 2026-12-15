const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('dashboard renders safe text, exports aggregates and reports stale errors', async () => {
  class Element {
    constructor() { this.children = []; this.events = {}; this.value = '24'; this.classList = {contains: () => true}; this.style = {}; }
    appendChild(n) { this.children.push(n); }
    replaceChildren() { this.children = []; }
    setAttribute() {}
    addEventListener(name, fn) { this.events[name] = fn; }
    click() {}
  }
  const elements = new Map();
  const doc = {hidden: false, getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); },
    createElement: () => new Element(), createElementNS: () => new Element(), addEventListener() {}};
  let fail = false, downloaded = false;
  const data = {metrics: [{kind: 'http', label: '<img onerror=alert(1)>', count: 1, p95_ms: 20}], trend: [],
    databases: {main: {exists: true, bytes: 42, journal_mode: 'delete'}}, open_connections: {},
    workers: {}, active_requests: 0, notes: ['Coverage note'], hours: 24,
    coverage: {capacity_truncated: true, capacity_lost_until: 12345,
      series_limit: 30000, dropped_series: 1, dropped_samples: 1}};
  const context = {document: doc, MutationObserver: class {observe() {}}, AbortController,
    setTimeout: () => 1, clearTimeout() {}, setInterval() {}, Blob,
    URL: {createObjectURL() { downloaded = true; return 'blob:diagnostics'; }, revokeObjectURL() {}},
    fetch: async () => { if (fail) throw new Error('offline'); return {ok: true, json: async () => data}; }};
  vm.runInNewContext(fs.readFileSync('static/database_health.js', 'utf8'), context);
  await elements.get('db-health-refresh').events.click();
  const texts = [];
  const walk = e => { if (e.textContent) texts.push(e.textContent); e.children.forEach(walk); };
  walk(elements.get('db-health-content'));
  assert(texts.includes('<img onerror=alert(1)>'));
  assert(texts.some(text => text.startsWith('Incomplete history:')));
  assert(texts.some(text => text.includes('zero errors does not establish an error-free window')));
  elements.get('db-health-download').events.click();
  assert(downloaded);
  fail = true;
  await elements.get('db-health-refresh').events.click();
  assert.match(elements.get('db-health-status').textContent, /stale/);
});
