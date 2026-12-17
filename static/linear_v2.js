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
  const number = (x, digits=2) => Number.isFinite(x) ? x.toLocaleString('en-US', {minimumFractionDigits:digits, maximumFractionDigits:digits}) : 'N/A';
  const percent = x => Number.isFinite(x) ? `${number(x)}%` : 'N/A';
  const weight = x => Number.isFinite(x) ? percent(x*100) : 'N/A';
  const money = x => Number.isFinite(x) ? `$${number(x)}` : 'N/A';
  const signed = x => Number.isFinite(x) ? `${x>=0?'+':''}${number(x)}` : 'N/A';
  const yesNo = x => x == null ? 'N/A' : x ? 'Yes' : 'No';
  function metric(parent,key,raw) {
    const card=node('div',undefined,parent);card.className='detail-metric-card';
    node('dt',key,card);node('dd',raw??'N/A',card);
  }
  function metrics(parent, entries, row=false) {
    const list=node('dl',undefined,parent);
    list.className=`action-detail-metrics${row?' linear-score-card-row':''}`;
    entries.forEach(([key,raw])=>metric(list,key,raw));return list;
  }
  function section(parent,title) {
    const card=node('section',undefined,parent);card.className='detail-card';node('h4',title,card);return card;
  }
  function explanation(parent,title,body) {
    const box=node('div',undefined,parent);box.className='action-detail-explanation';
    node('h5',title,box);node('p',body,box);
  }
  function normalization(key, inputs, settings, potentialStatus) {
    const n=x=>number(x,2), bracket=x=>x<0?`(${n(x)})`:n(x);
    const range=(input,low,high)=>[input,low,high].every(Number.isFinite)
      ? `(${n(input)} − ${bracket(low)}) ÷ (${n(high)} − ${bracket(low)})` : 'Calculation unavailable';
    switch(key) {
      case 'expected_price_cagr': {
        const low=Number.isFinite(settings.reserve_benchmark_yield_pct)&&Number.isFinite(settings.min_equity_excess_cagr_pct)
          ? settings.reserve_benchmark_yield_pct+settings.min_equity_excess_cagr_pct : null;
        return range(inputs.expected_cagr_pct,low,settings.expected_full_cagr);
      }
      case 'base_price_cagr': return range(inputs.base_cagr_pct,settings.base_min_cagr,settings.base_full_cagr);
      case 'core_net_support': return range(inputs.core_net_support,settings.core_min,settings.core_full);
      case 'bear_resilience': return [inputs.bear_loss_pct,settings.bear_full_loss_pct].every(Number.isFinite)
        ? `1 − limit(${n(inputs.bear_loss_pct)} ÷ ${n(settings.bear_full_loss_pct)}, 0, 1)` : 'Calculation unavailable';
      case 'potential_net_adjustment': return potentialStatus==='unavailable' ? 'Unavailable → no adjustment'
        : [inputs.potential_net_support,settings.potential_full].every(Number.isFinite)
          ? `${bracket(inputs.potential_net_support)} ÷ ${n(settings.potential_full)}` : 'Calculation unavailable';
      default: return 'Calculation unavailable';
    }
  }
  function renderScoreCalculation(container,item,detail,inputs,settings) {
    const card=section(container,'Linear Score Calculation');card.className+=' linear-v2-score';
    metrics(card,[['Linear Score',number(item.linear_allocation_score,4)],
      ['Linear Score Before Frontier Boost',number(detail.linear_score_before_frontier_boost,4)],
      ['Frontier Score',`${number(detail.frontier_optionality_score,1)} / 5`],
      ['Maximum Frontier Boost',percent(detail.frontier_max_boost_pct)],
      ['Frontier Boost Factor',number(detail.frontier_optionality_boost_factor,4)],
      ['Frontier Boost Applied',yesNo(detail.frontier_optionality_applied)],
      ['Frontier Boost Status',detail.frontier_optionality_applied_reason],
      ['Minimum Score',number(item.linear_min_score_threshold??settings.score_threshold,4)],
      ['Eligible for Sizing',yesNo(detail.eligible)]]);
    const table=node('table',undefined,card);table.className='linear-v2-score-table';
    node('caption','How each input contributes to the Linear Score',table);
    const header=node('tr',undefined,node('thead',undefined,table));
    const columns=['Component','Input → normalization','Normalized Score','Weight','Contribution'];
    columns.forEach(label=>{const th=node('th',label,header);th.setAttribute('scope','col');});
    const body=node('tbody',undefined,table);
    const definitions=[
      ['expected_price_cagr','expected_weight','Expected CAGR',percent(inputs.expected_cagr_pct)],
      ['base_price_cagr','base_weight','Base CAGR',percent(inputs.base_cagr_pct)],
      ['core_net_support','core_weight','Core Net support',signed(inputs.core_net_support)],
      ['bear_resilience','downside_weight','Bear Midpoint Loss',percent(inputs.bear_loss_pct)],
      ['potential_net_adjustment','potential_weight','Potential Net support',detail.potential_status==='unavailable'?'Unavailable':signed(inputs.potential_net_support)],
    ];
    definitions.forEach(([key,setting,label,input])=>{
      const tr=node('tr',undefined,body);
      const title=node('th',labels[key],tr);title.setAttribute('scope','row');
      const formula=node('td',undefined,tr);formula.setAttribute('data-label',columns[1]);
      node('strong',`${label}: ${input}`,formula);
      const equation=node('span',normalization(key,inputs,settings,detail.potential_status),formula);
      equation.className='linear-v2-equation';
      const normalized=detail.components?.[key],contribution=detail.contributions?.[key];
      [number(normalized,4),weight(settings[setting]),number(contribution,4)].forEach((raw,i)=>{
        const cell=node('td',raw,tr);cell.setAttribute('data-label',columns[i+2]);
        if(i===2)cell.className=Number.isFinite(contribution)&&contribution<0?'pnl-negative':'linear-v2-contribution';
      });
    });
    const sum=node('div',undefined,card);sum.className='linear-v2-score-total';
    node('strong','Final Linear Score',sum);
    const contributions=definitions.map(([key])=>detail.contributions?.[key]);
    const terms=contributions.every(Number.isFinite)?contributions.map((x,i)=>`${i?(x<0?' − ':' + '):x<0?'−':''}${number(Math.abs(x),4)}`).join(''):null;
    node('span',terms===null?'Contribution breakdown unavailable':`limit(limit(${terms}, 0, 1) × ${number(detail.frontier_optionality_boost_factor ?? 1,4)}, 0, 1) = ${number(item.linear_allocation_score,4)}`,sum);
    node('p','Contribution = normalized score × weight. Normalized scores are limited to 0–1; Potential is limited to −1–+1. The component sum is limited to 0–1, then multiplied by the Frontier factor when its return and rating/ownership checks pass, and capped at 1. The minimum score, Base return and Bear loss checks block allocation only. Allocation eligibility uses the score before Frontier. The manual score is 0–5; its factor is 1 + maximum boost × score / 5. The maximum boost limits the score increase; allocation weight can rise by more near the threshold. Displayed values are rounded; the final score uses the full-precision API calculation.',card).className='muted';
    const detailBox=node('details',undefined,card);node('summary','Normalization ranges and allocation input',detailBox);
    metrics(detailBox,[['Expected CAGR Floor',Number.isFinite(settings.reserve_benchmark_yield_pct)&&Number.isFinite(settings.min_equity_excess_cagr_pct)?percent(settings.reserve_benchmark_yield_pct+settings.min_equity_excess_cagr_pct):'N/A'],
      ['Expected CAGR Full Score',percent(settings.expected_full_cagr)],['Base CAGR Floor',percent(settings.base_min_cagr)],
      ['Base CAGR Full Score',percent(settings.base_full_cagr)],['Core Support Floor',signed(settings.core_min)],
      ['Core Support Full Score',signed(settings.core_full)],['Bear Loss at Zero Resilience',percent(settings.bear_full_loss_pct)],
      ['Potential Support at Full Adjustment',number(settings.potential_full)],
      ['Core Bull Support',number(inputs.core_bull_support)],['Core Bear Support',number(inputs.core_bear_support)],
      ['Potential Availability',detail.potential_status||'unavailable'],
      ['Score Above Minimum',number(item.linear_allocation_score_input,4)]]);
  }
  function renderExplanation(container,item) {
    if(!container||!item)return;
    const detail=item.allocation_details||{},inputs=detail.inputs||{},settings=detail.settings||{};
    renderScoreCalculation(container,item,detail,inputs,settings);
    const summary=section(container,'Action Summary');
    if(item.allocation_status==='pending_data') {
      const notice=node('p','Pending allocation data: execution is blocked; unavailable targets are not liquidation instructions.',summary);
      notice.className='status warning';
    } else if(detail.reason) node('p',detail.reason,summary);
    metrics(summary,[['Symbol',item.symbol],['Company Name',item.company_name],['Action',item.action],
      ['Action Amount',money(item.executable_action_amount)],['Action Shares Amount',number(item.suggested_share_count,0)],
      ['Rating',item.rating],['Current Price',money(item.current_price??inputs.current_price)],
      ['Current Market Value',money(item.current_position_market_value)],
      ['Expected Price',money(inputs.effective_expected_price??item.expected_price_effective??item.expected_price)],
      ['Upside',percent(item.upside)],['Expected CAGR',percent(inputs.expected_cagr_pct??item.expected_cagr)],
      ['Funding Status',item.funding_status]]);
    const position=section(container,'Position vs Target Band');
    const total=item.portfolio_value_used??item.total_portfolio_value;
    const targetValue=Number.isFinite(total)&&Number.isFinite(item.target_weight_mid)?total*item.target_weight_mid/100:null;
    metrics(position,[['Current Position Market Value',money(item.current_position_market_value)],
      ['Target Gap Amount',money(item.target_gap_amount)],['Target Market Value',money(targetValue)],
      ['Current Position Weight',percent(item.current_position_weight)],['Target Low',percent(item.target_weight_low)],
      ['Target Mid',percent(item.target_weight_mid)],['Target High',percent(item.target_weight_high)],
      ['Gap to Mid',percent(item.position_gap_to_mid)]]);
    const target=section(container,'Target Band Calculation');
    metrics(target,[['Linear Score',number(item.linear_allocation_score,4)],
      ['Minimum Score Threshold',number(item.linear_min_score_threshold??settings.score_threshold,4)],
      ['Score Allocation Power',number(item.linear_score_allocation_power??settings.allocation_power)],
      ['Allocation Weight',number(item.linear_allocation_weight,4)],
      ['Total Allocation Weight',number(item.linear_total_powered_score,4)],
      ['Target Allocation Pool',percent(item.linear_target_allocation_pool)],
      ['Pre-Cap Target Mid',percent(item.linear_target_mid_before_caps)],['Individual Cap',percent(item.linear_effective_cap)],
      ['Cap Reason',item.linear_cap_reason],['Combined Speculative Limit Applied',yesNo(item.speculative_group_cap_applied)],
      ['Pre-Reserve Target Mid',percent(item.pre_reserve_target_mid)],['Reserve Scale Factor',number(item.reserve_scale_factor,4)],
      ['Add Band Tolerance',percent(item.linear_add_band_tolerance_pct)],['Trim Band Tolerance',percent(item.linear_trim_band_tolerance_pct)],
      ['Final Target Low',percent(item.target_weight_low)],['Final Target Mid',percent(item.target_weight_mid)],
      ['Final Target High',percent(item.target_weight_high)]]);
    explanation(target,'How this target band is calculated','The score above the minimum threshold is raised to the configured allocation power and normalized across eligible stocks. Individual and combined limits apply before Dynamic Reserve scales the targets. Residual capacity stays in cash. Add and trim tolerances define the band around the final midpoint.');
    const guardrails=section(container,'Guardrails');
    (detail.gates||[]).forEach(g=>{
      const scoreGate=g.name==='Score above threshold';
      const format=x=>typeof x==='number'?(scoreGate?number(x,4):percent(x)):x;
      metrics(guardrails,[[g.name,g.passed?'Pass':'Fail'],['Actual',format(g.value)],['Required',format(g.threshold)]],true);
    });
    (detail.missing_data||[]).forEach(message=>{const p=node('p',message,guardrails);p.className='status warning';});
    explanation(guardrails,'Allocation rules','Owned Hold positions can retain a target but cannot receive additions. A valid zero target can imply an exit even while the analytical rating remains Hold. Bear losses describe five-year terminal outcomes; they are not maximum possible losses or interim drawdown limits. Price returns exclude dividends.');
    const context=section(container,'Scenario and Price Context');
    metrics(context,[['Bear Midpoint',money(inputs.bear_midpoint)],['Base Midpoint',money(inputs.base_midpoint)],
      ['Bear Terminal Return',percent(inputs.bear_return_pct)],['Bear-Low Loss',weight(inputs.bear_low_loss_fraction)],
      ['Probability-Weighted Scenario CAGR',percent(inputs.probability_weighted_scenario_cagr_pct)],
      ['Scoring Price Basis',money(item.allocation_price_basis)],['Original Analysis-Price Basis',money(item.analysis_price_basis)],
      ['Verified Execution Price',money(item.manual_verified_price)]]);
    if(detail.stale_overlay_internal_fallback) {const p=node('p','Stale overlay ignored: coherent internal scenario fallback is used.',context);p.className='status warning';}
    const metadata=node('details',undefined,context);node('summary','Version and methodology details',metadata);
    metrics(metadata,[['Analysis Version ID',item.analysis_version_id],['Allocation Model',item.linear_model_version],
      ['Scoring Methodology',item.score_methodology],['Effective Scenario Source',item.effective_scenario_source]]);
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
