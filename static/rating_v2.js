/* Rating presentation only. All calculations and decisions belong to the API. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.BakingMoneyRatingV2 = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const fields = [
    ['strong_buy_min_expected_cagr', 'Strong Buy: minimum expected CAGR (%)'],
    ['strong_buy_min_core_net', 'Strong Buy: minimum Core Net support'],
    ['strong_buy_min_core_bull_support', 'Strong Buy: minimum Core Bull support'],
    ['strong_buy_min_base_cagr', 'Strong Buy: minimum Base CAGR (%)'],
    ['strong_buy_max_bear_loss', 'Strong Buy: Bear midpoint five-year loss limit (%)'],
    ['buy_min_expected_cagr', 'Buy: minimum expected CAGR (%)'],
    ['buy_min_core_net', 'Buy: minimum Core Net support'],
    ['buy_min_base_cagr', 'Buy: minimum Base CAGR (%)'],
    ['buy_max_bear_loss', 'Buy: Bear midpoint five-year loss limit (%)'],
    ['speculative_buy_min_expected_cagr', 'Speculative Buy: minimum expected CAGR (%)'],
    ['speculative_buy_min_core_net', 'Speculative Buy: minimum Core Net support'],
    ['speculative_buy_min_base_cagr', 'Speculative Buy: minimum Base CAGR (%)'],
    ['speculative_buy_max_bear_loss', 'Speculative Buy: Bear midpoint five-year loss limit (%)'],
    ['strong_sell_max_expected_cagr', 'Strong Sell: maximum expected CAGR (%)'],
    ['strong_sell_max_core_net', 'Strong Sell: maximum Core Net support'],
    ['strong_sell_min_core_bear_support', 'Strong Sell: minimum Core Bear support'],
    ['sell_max_expected_cagr', 'Sell: maximum expected CAGR (%)'],
    ['sell_low_return_threshold', 'Sell: low-return CAGR threshold, strict less than (%)'],
    ['sell_max_core_net', 'Low-return Sell: maximum Core Net support'],
    ['sell_min_core_bear_support', 'Low-return Sell: minimum Core Bear support'],
  ];
  const metrics = {
    current_price: 'Current-price basis', effective_expected_price: 'Effective expected price',
    expected_cagr_pct: 'Expected-price CAGR', base_cagr_pct: 'Base-price CAGR',
    bear_return_pct: 'Bear midpoint five-year return', core_net_support: 'Core Net support',
    core_bull_support: 'Core Bull support', core_bear_support: 'Core Bear support',
    bear_midpoint: 'Bear midpoint price', base_midpoint: 'Base midpoint price',
  };
  function node(tag, text, parent) {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (parent) parent.appendChild(n);
    return n;
  }
  function number(value, metric = '') {
    if (!Number.isFinite(value)) return 'N/A';
    return value.toLocaleString(undefined, { maximumFractionDigits: 4 }) + (metric.endsWith('_pct') ? '%' : '');
  }
  function renderSettings(container, settings = {}) {
    if (!container) return;
    container.replaceChildren();
    fields.forEach(([key, title]) => {
      const label = node('label', title, container);
      const input = node('input', undefined, label);
      input.type = 'number'; input.step = '0.01'; input.required = true;
      input.setAttribute('data-rating-v2-setting', key);
      if (key.endsWith('max_bear_loss')) { input.min = '0'; input.max = '100'; }
      if (key.endsWith('_support')) input.min = '0';
      input.value = settings[key] === undefined ? '' : String(settings[key]);
    });
  }
  function readSettings(container) {
    const result = {};
    container?.querySelectorAll('[data-rating-v2-setting]').forEach(input => {
      const key = input.getAttribute('data-rating-v2-setting');
      const text = String(input.value).trim();
      if (!text || !Number.isFinite(Number(text))) throw new Error(`${key}: a finite number is required.`);
      result[key] = Number(text);
    });
    return result;
  }
  function renderExplanation(container, details) {
    if (!container || !details) return;
    const panel = node('details', undefined, container);
    panel.className = 'detail-card rating-v2-explanation';
    node('summary', `Rating criteria: ${details.rating}`, panel);
    const verdict = node('p', details.reason || '', panel);
    verdict.className = 'rating-verdict';
    const info = node('div', undefined, panel);
    info.className = 'rating-info-grid';
    [
      ['Five-year returns', 'Price returns exclude interim dividends. The Bear midpoint loss limit is not a maximum possible loss or an interim drawdown limit; actual losses can be greater.'],
      ['Allocation price basis', 'Linear v2 uses the latest analysis, with ratings and returns recalculated on its sizing-price basis. Legacy-only portfolios retain the legacy evaluator.'],
      ['Rating model', details.model_version || 'N/A'],
    ].forEach(([title, text]) => {
      const card = node('div', undefined, info); card.className = 'rating-info-card';
      node('h4', title, card); node('p', text, card);
    });
    const inputs = node('dl', undefined, panel);
    inputs.className = 'rating-input-grid';
    Object.entries(details.inputs || {}).forEach(([key, value]) => {
      const card = node('div', undefined, inputs); card.className = 'rating-input-card';
      node('dt', metrics[key] || key, card); node('dd', number(value, key), card);
    });
    (details.missing_data || []).forEach(message => node('p', message, panel));
    (details.candidates || []).forEach(candidate => {
      node('h4', `${candidate.rating}: ${candidate.passed ? 'Pass' : 'Fail'}`, panel);
      const wrap = node('div', undefined, panel); wrap.className = 'table-wrap';
      const table = node('table', undefined, wrap);
      const tr = node('tr', undefined, node('thead', undefined, table));
      ['Criterion', 'Actual', 'Required', 'Margin', 'Result'].forEach(title => node('th', title, tr));
      const body = node('tbody', undefined, table);
      (candidate.gates || []).forEach(gate => {
        const row = node('tr', undefined, body);
        [metrics[gate.metric] || gate.metric, number(gate.value, gate.metric),
          `${gate.operator} ${number(gate.threshold, gate.metric)}`, number(gate.margin, gate.metric),
          gate.passed ? 'Pass' : 'Fail'].forEach(value => node('td', String(value), row));
      });
    });
  }
  return { renderSettings, readSettings, renderExplanation };
});
