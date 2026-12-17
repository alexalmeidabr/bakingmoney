const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag = 'div') { this.tagName = tag; this.children = []; this.attributes = {}; this.value = ''; this.textContent = ''; }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name]; }
  querySelectorAll(selector) {
    const all = this.children.flatMap(child => [child, ...child.querySelectorAll(selector)]);
    return all.filter(child => child.attributes['data-rating-v2-setting'] !== undefined);
  }
}
const document = { createElement: tag => new Element(tag) };
const defaults = {
  strong_buy_min_expected_cagr: 15, strong_buy_min_core_net: 1.5, strong_buy_min_core_bull_support: 2,
  strong_buy_min_base_cagr: 10, strong_buy_max_bear_loss: 50,
  buy_min_expected_cagr: 10, buy_min_core_net: -1, buy_min_base_cagr: 8, buy_max_bear_loss: 60,
  speculative_buy_min_expected_cagr: 15, speculative_buy_min_core_net: -2,
  speculative_buy_min_base_cagr: 5, speculative_buy_max_bear_loss: 80,
  strong_sell_max_expected_cagr: 0, strong_sell_max_core_net: -2, strong_sell_min_core_bear_support: 2,
  sell_max_expected_cagr: 0, sell_low_return_threshold: 3.7, sell_max_core_net: -.5, sell_min_core_bear_support: 1,
};

function moduleUnderTest() {
  assert(fs.existsSync('static/rating_v2.js'), 'The v2 configuration and explanation UI must exist');
  const context = { module: { exports: {} }, document };
  vm.runInNewContext(fs.readFileSync('static/rating_v2.js', 'utf8'), context);
  return context.module.exports;
}

test('rating settings keep signed Core floors and reject empty numbers', () => {
  const api = moduleUnderTest();
  const root = new Element();
  api.renderSettings(root, defaults);
  const inputs = root.querySelectorAll('[data-rating-v2-setting]');
  const core = inputs.find(n => n.attributes['data-rating-v2-setting'] === 'buy_min_core_net');
  assert(core);
  assert.equal(Number(core.value), -1);
  assert.equal(api.readSettings(root).buy_min_core_net, -1);
  core.value = '';
  assert.throws(() => api.readSettings(root), /required|number/i);
});

test('reloading settings restores saved values and exposes Bear midpoint meaning', () => {
  const api = moduleUnderTest();
  const root = new Element();
  api.renderSettings(root, defaults);
  const field = root.querySelectorAll('[data-rating-v2-setting]').find(n => n.attributes['data-rating-v2-setting'] === 'buy_max_bear_loss');
  field.value = '75';
  assert.equal(api.readSettings(root).buy_max_bear_loss, 75);
  api.renderSettings(root, defaults);
  assert.equal(api.readSettings(root).buy_max_bear_loss, 60);
  const texts = collect(root);
  assert(texts.some(t => /midpoint/i.test(t) && /loss/i.test(t)));
});

function collect(root) { return [root.textContent || '', ...root.children.flatMap(collect)]; }

test('explanation shows failed gates, price basis and uncertainty using safe text', () => {
  const api = moduleUnderTest();
  const root = new Element();
  api.renderExplanation(root, { rating: 'Hold', reason: '<img onerror=alert(1)>', model_version: 'rating_v2_2026_12_16',
    inputs: { current_price: 100, effective_expected_price: 150, expected_cagr_pct: 8.44, base_cagr_pct: 5,
              bear_return_pct: -70, core_net_support: -.6, core_bull_support: .8, core_bear_support: 1.4 },
    missing_data: [], candidates: [{ rating: 'Buy', passed: false, gates: [{ metric: 'bear_return_pct', operator: '>=',
          value: -70, threshold: -60, margin: -10, passed: false }] }] });
  const text = collect(root).join(' ');
  assert.match(text, /100/);
  assert.match(text, /150/);
  assert.match(text, /-70/);
  assert.match(text, /-60/);
  assert.match(text, /Fail/i);
  assert.match(text, /midpoint/i);
  assert.match(text, /not.*maximum|not.*worst/i);
  assert(text.includes('<img onerror=alert(1)>'));
});

test('pending data explains the missing input without inventing zero', () => {
  const api = moduleUnderTest();
  const root = new Element();
  api.renderExplanation(root, { rating: 'Pending data', reason: 'Missing Core Bear', inputs: {}, missing_data: ['Missing Core Bear'], candidates: [] });
  assert.match(collect(root).join(' '), /Missing Core Bear/);
  assert(!collect(root).includes('0.00'));
});

test('rating context and each API input use compact cards while preserving the gate table', () => {
  const root = new Element();
  moduleUnderTest().renderExplanation(root, { rating:'Buy', reason:'Buy criteria met', model_version:'rating_v2',
    inputs:{current_price:100, expected_cagr_pct:11.5},
    candidates:[{rating:'Buy',passed:true,gates:[{metric:'expected_cagr_pct',value:11.5,threshold:10,margin:1.5,operator:'>=',passed:true}]}] });
  const all = element => [element, ...element.children.flatMap(all)];
  const nodes=all(root);
  assert.equal(nodes.filter(n=>n.className==='rating-info-card').length,3);
  assert.equal(nodes.filter(n=>n.className==='rating-input-card').length,2);
  assert.equal(nodes.filter(n=>n.tagName==='table').length,1);
  assert.equal(nodes.filter(n=>n.tagName==='details').length,0);
  assert.equal(nodes.filter(n=>n.tagName==='section').length,1);
  assert.match(collect(root).join(' '),/Current-price basis.*100/);
  assert.match(collect(root).join(' '),/Buy: Pass/);
});
