/* Presentation only: allocation decisions and arithmetic come from the API. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.BakingMoneyLinearV2 = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const fields = [
    ['expected_weight', 'Expected-price CAGR weight', .40], ['base_weight', 'Base-price CAGR weight', .20],
    ['core_weight', 'Core support weight', .25], ['downside_weight', 'Bear resilience weight', .10],
    ['potential_weight', 'Potential signed adjustment weight', .05],
    ['expected_full_cagr', 'Expected-price CAGR at full contribution (%)', 25],
    ['base_min_cagr', 'Minimum Base CAGR (%)', 0], ['base_full_cagr', 'Base CAGR at full contribution (%)', 20],
    ['core_min', 'Core support zero-contribution endpoint', -3], ['core_full', 'Core support full-contribution endpoint', 3],
    ['potential_full', 'Potential support for full signed adjustment', 2],
    ['bear_full_loss_pct', 'Bear midpoint loss at zero resilience (%)', 80],
    ['max_bear_loss_pct', 'Maximum eligible Bear midpoint loss (%)', 80],
    ['score_threshold', 'Minimum Linear score', .30], ['allocation_power', 'Score-excess allocation power', 1],
    ['max_single_stock_pct', 'Maximum single-stock target (%)', 10],
    ['speculative_stock_cap_pct', 'Speculative Buy individual maximum (%)', 3],
    ['speculative_group_cap_pct', 'Speculative Buy combined maximum (%)', 10],
    ['bear_low_loss_budget_pct', 'Bear-low loss budget per position (% NAV)', 3],
    ['reserve_benchmark_yield_pct', 'Reserve benchmark yield (%)', 3.7],
    ['min_equity_excess_cagr_pct', 'Minimum equity excess CAGR (%)', 2],
    ['full_equity_excess_cagr_pct', 'Full-attractiveness equity excess CAGR (%)', 5.5],
    ['max_reserve_pct', 'Maximum Dynamic Reserve (%)', 80],
  ];
  const labels = { expected_price_cagr:'Expected-price CAGR', base_price_cagr:'Base-price CAGR',
    core_net_support:'Core Net support', bear_resilience:'Bear resilience', potential_net_adjustment:'Potential signed adjustment' };
  function node(tag, value, parent) {
    const n=document.createElement(tag); if(value!==undefined)n.textContent=String(value);
    if(parent)parent.appendChild(n);return n;
  }
  function value(x) { return Number.isFinite(x) ? String(Math.round(x*1000000)/1000000) : 'N/A'; }
  function renderSettings(container, settings={}) {
    if(!container)return;container.replaceChildren();
    fields.forEach(([key,title,initial])=>{
      const label=node('label',title,container),input=node('input',undefined,label);
      input.type='number';input.step='.01';input.required=true;
      input.setAttribute('data-linear-v2-setting',key);input.value=String(settings[key]??initial);
    });
  }
  function readSettings(container) {
    const result={};container?.querySelectorAll('[data-linear-v2-setting]').forEach(input=>{
      const key=input.getAttribute('data-linear-v2-setting'),raw=String(input.value).trim();
      if(!raw||!Number.isFinite(Number(raw)))throw Error(`${key}: a finite number is required.`);
      result[key]=Number(raw);
    });return result;
  }
  function metric(parent,key,raw) { node('dt',key,parent);node('dd',typeof raw==='number'?value(raw):raw??'N/A',parent); }
  function renderExplanation(container,item) {
    if(!container||!item)return;
    const detail=item.allocation_details||{},card=node('section',undefined,container);card.className='detail-card';
    node('h4','Linear v2 allocation',card);
    node('p',item.allocation_status==='pending_data'?'Pending allocation data: execution is blocked; unavailable targets are not liquidation instructions.':detail.reason||'',card);
    node('p',`Allocation model: ${item.linear_model_version||'N/A'}. Potential is a signed adjustment capped at its configured weight; unavailable Potential adds no adjustment.`,card);
    const list=node('dl',undefined,card);
    metric(list,'Symbol',item.symbol);metric(list,'Analysis version ID',item.analysis_version_id);
    metric(list,'Scoring price basis',item.allocation_price_basis);
    metric(list,'Original analysis-price basis',item.analysis_price_basis);
    metric(list,'Scoring methodology',item.score_methodology);
    metric(list,'Effective scenario source',item.effective_scenario_source);
    if (detail.stale_overlay_internal_fallback) node('p','Stale overlay ignored: coherent internal scenario fallback is used.',card);
    metric(list,'Verified execution price',item.manual_verified_price);
    metric(list,'Rating',item.rating);metric(list,'Score',item.linear_allocation_score);
    metric(list,'Potential availability',detail.potential_status||'unavailable');
    Object.entries(detail.inputs||{}).forEach(([key,raw])=>metric(list,key.replaceAll('_',' '),raw));
    Object.entries(detail.components||{}).forEach(([key,raw])=>metric(list,`${labels[key]||key}: normalized`,raw));
    Object.entries(detail.contributions||{}).forEach(([key,raw])=>metric(list,`${labels[key]||key}: score contribution`,raw));
    metric(list,'Score threshold',item.linear_min_score_threshold);metric(list,'Allocation power',item.linear_score_allocation_power);
    metric(list,'Pre-cap target (% NAV)',item.linear_target_mid_before_caps);
    metric(list,'Individual cap (% NAV)',item.linear_effective_cap);
    metric(list,'Cap reason',item.linear_cap_reason);
    metric(list,'Combined speculative limit applied',item.speculative_group_cap_applied?'Yes':'No');
    metric(list,'Capped target before reserve (% NAV)',item.pre_reserve_target_mid);
    metric(list,'Reserve scale',item.reserve_scale_factor);
    metric(list,'Final target low (% NAV)',item.target_weight_low);
    metric(list,'Final target midpoint (% NAV)',item.target_weight_mid);
    metric(list,'Final target high (% NAV)',item.target_weight_high);
    metric(list,'Action',item.action);metric(list,'Suggested whole shares',item.suggested_share_count);
    metric(list,'Executable amount',item.executable_action_amount);metric(list,'Funding status',item.funding_status);
    (detail.gates||[]).forEach(g=>node('p',`${g.name}: ${g.passed?'Pass':'Fail'}; actual ${typeof g.value==='number'?value(g.value):g.value}; required ${g.threshold}`,card));
    (detail.missing_data||[]).forEach(message=>node('p',message,card));
    node('p','Owned Hold positions can retain a target but cannot receive additions. A valid zero target can imply an exit even while the analytical rating remains Hold.',card);
    node('p','Targets reflect score excess, individual and combined limits, then Dynamic Reserve. Residual capacity stays in cash. Bear losses describe five-year terminal outcomes; they are not maximum possible losses or interim drawdown limits. Price returns exclude dividends.',card);
  }
  function support(item,category) {
    const detail=item.allocation_details||{},inputs=detail.inputs||{};
    return value(inputs[category==='Core'?'core_net_support':'potential_net_support']);
  }
  function updateSupportHeaders(table,usesV2) {
    for (const [key,label] of [['core_confidence_diff','Core'],['potential_confidence_diff','Potential']]) {
      const header=table?.querySelector(`[data-sort-key="${key}"]`);
      if(header)header.textContent=usesV2?`${label} Net support`:`${label} Confidence`;
    }
  }
  return {renderSettings,readSettings,renderExplanation,support,updateSupportHeaders};
});
