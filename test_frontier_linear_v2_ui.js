const test = require('node:test');
const assert = require('node:assert/strict');
const ui = require('./static/linear_v2.js');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; }
  appendChild(child) { this.children.push(child); }
  setAttribute() {}
  text() { return [this.textContent, ...this.children.map(child => child.text())].join(' '); }
}
test('v2 explanation shows component sum, Frontier multiplier and final score', () => {
  global.document = {createElement: tag => new Element(tag)};
  try {
    const container = new Element('div');
    ui.renderExplanation(container, {linear_allocation_score: .69, allocation_details: {
      eligible: true, linear_score_before_frontier_boost: .6, frontier_optionality_score: 5,
      frontier_max_boost_pct: 15, frontier_optionality_boost_factor: 1.15,
      frontier_optionality_applied: true, frontier_optionality_applied_reason: 'Applied',
      contributions: {expected_price_cagr: .25, base_price_cagr: .15, core_net_support: .1,
        bear_resilience: .075, potential_net_adjustment: .025}
    }});
    const text = container.text();
    for (const phrase of ['Linear Score Before Frontier Boost 0.6000', 'Frontier Score 5.0 / 5',
      'Maximum Frontier Boost 15.00%', 'Frontier Boost Factor 1.1500',
      '× 1.1500, 0, 1) = 0.6900', 'Allocation eligibility uses the score before Frontier']) {
      assert.ok(text.includes(phrase), phrase);
    }
  } finally { delete global.document; }
});
