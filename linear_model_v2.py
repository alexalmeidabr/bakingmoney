"""Approved, versioned Linear v2 policy. Pure calculations; no database or IO."""

import math
from numbers import Real

from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2, SUPPORT_CALCULATION_V2
from rating_model_v2 import evaluate_rating_v2

LINEAR_MODEL_V2 = 'linear_v2_2026_12_16'
FRONTIER_POLICY_VERSION = 'linear_v2_frontier_allocation_independent_2026_12_17'
DEFAULT_LINEAR_SETTINGS_V2 = {
    'expected_weight': .40, 'base_weight': .20, 'core_weight': .25,
    'downside_weight': .10, 'potential_weight': .05,
    'expected_full_cagr': 25.0, 'base_min_cagr': 0.0, 'base_full_cagr': 20.0,
    'core_min': -3.0, 'core_full': 3.0, 'potential_full': 2.0,
    'bear_full_loss_pct': 80.0, 'max_bear_loss_pct': 80.0,
    'score_threshold': .30, 'allocation_power': 1.0,
    'max_single_stock_pct': 10.0, 'speculative_stock_cap_pct': 3.0,
    'speculative_group_cap_pct': 10.0, 'bear_low_loss_budget_pct': 3.0,
    'reserve_benchmark_yield_pct': 3.7, 'min_equity_excess_cagr_pct': 2.0,
    'full_equity_excess_cagr_pct': 5.5, 'max_reserve_pct': 80.0,
}
WEIGHTS = {'expected_price_cagr': 'expected_weight', 'base_price_cagr': 'base_weight',
           'core_net_support': 'core_weight', 'bear_resilience': 'downside_weight',
           'potential_net_adjustment': 'potential_weight'}
BUY_RATINGS = {'Strong Buy', 'Buy', 'Speculative Buy'}


def number(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def clip(value, minimum=0.0, maximum=1.0):
    return min(maximum, max(minimum, value))


def normalized(value, minimum, full):
    return clip((value - minimum) / (full - minimum))


def minimum_return(settings):
    return settings['reserve_benchmark_yield_pct'] + settings['min_equity_excess_cagr_pct']


def validate_linear_settings_v2(settings=None):
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('linear_settings_v2 must be an object')
    result = dict(DEFAULT_LINEAR_SETTINGS_V2)
    for key, raw in (settings or {}).items():
        if key not in result:
            raise ValueError(f'Unknown Linear v2 setting: {key}')
        value = number(raw)
        if value is None:
            raise ValueError(f'{key} must be finite numeric data')
        if abs(value) > 10000:
            raise ValueError(f'{key} is outside the supported range')
        result[key] = value
    for key in result:
        if (key.endswith('_pct') or key.endswith('_weight')) and result[key] < 0:
            raise ValueError(f'{key} must be nonnegative')
        if (key.endswith('_pct') and 'cagr' not in key and 'yield' not in key) and result[key] > 100:
            raise ValueError(f'{key} must not exceed 100%')
    if not math.isclose(sum(result[k] for k in WEIGHTS.values()), 1, abs_tol=1e-10):
        raise ValueError('Linear v2 component weights must sum to 1')
    if not 0 <= result['score_threshold'] < 1:
        raise ValueError('Score threshold must be at least zero and below one')
    if not .5 <= result['allocation_power'] <= 5:
        raise ValueError('Allocation power must be between 0.5 and 5')
    if not result['core_min'] < result['core_full']:
        raise ValueError('Core normalization endpoints must be increasing')
    if not result['base_min_cagr'] < result['base_full_cagr']:
        raise ValueError('Base normalization endpoints must be increasing')
    if not minimum_return(result) < result['expected_full_cagr']:
        raise ValueError('Expected full CAGR must exceed the benchmark plus minimum excess CAGR')
    if not 0 <= result['min_equity_excess_cagr_pct'] < result['full_equity_excess_cagr_pct']:
        raise ValueError('Reserve excess CAGR endpoints must be increasing')
    if result['potential_full'] <= 0 or result['bear_full_loss_pct'] <= 0:
        raise ValueError('Potential and Bear normalization scales must be positive')
    return result


def evaluate_linear_v2(item, *, settings=None, rating_settings=None, frontier_max_boost_pct=10.0):
    settings = validate_linear_settings_v2(settings)
    maximum = number(frontier_max_boost_pct)
    if maximum is None or not 0 <= maximum <= 20:
        raise ValueError('Frontier maximum boost must be between 0 and 20')
    raw_frontier = item.get('frontier_optionality_score')
    frontier = 0.0 if raw_frontier is None or raw_frontier == '' else number(raw_frontier)
    if frontier is None or not 0 <= frontier <= 5:
        raise ValueError('Frontier Score must be between 0 and 5')
    result = {'symbol': item.get('symbol'), 'model_version': LINEAR_MODEL_V2,
              'version_id': item.get('analysis_version_id'), 'price_basis': item.get('current_price'),
              'status': 'pending_data', 'score': None, 'cap': None, 'eligible': False,
              'buy_allowed': False, 'rating': 'Pending data', 'components': {},
              'inputs': {}, 'gates': [], 'missing_data': [], 'potential_status': 'unavailable'}
    result.update(frontier_policy_version=FRONTIER_POLICY_VERSION,
                  frontier_optionality_score=frontier, frontier_max_boost_pct=maximum,
                  linear_score_before_frontier_boost=None,
                  frontier_optionality_boost_factor=1.0, frontier_optionality_applied=False,
                  frontier_optionality_applied_reason='Pending allocation data')
    internal_fallback = item.get('effective_scenario_source') == 'internal_scenarios'
    details = evaluate_rating_v2(
        current_price=item.get('current_price'),
        expected_price=item.get('expected_price_effective', item.get('expected_price')),
        scenarios=item.get('effective_scenarios'), support_preview=item.get('support_preview'),
        final_scenario_stale=bool(item.get('final_scenario_stale')) and not internal_fallback,
        settings=rating_settings,
    )
    result['rating_details'] = details
    result['missing_data'].extend(details['missing_data'])
    if item.get('score_methodology') != FIVE_YEAR_OUTCOME_V2:
        result['missing_data'].append('Allocation requires the five-year outcome v2 scoring rubric')
    if result['missing_data']:
        result['reason'] = '; '.join(result['missing_data'])
        return result
    values = dict(details['inputs'])
    scenarios = item['effective_scenarios']
    bear = next(s for s in scenarios if s.get('scenario_name', s.get('name')) == 'Bear')
    price = values['current_price']
    values['bear_loss_pct'] = max(0.0, -values['bear_return_pct'])
    values['bear_low_loss_fraction'] = max(0.0, 1 - bear['price_low'] / price)
    values['probability_weighted_scenario_cagr_pct'] = sum(
        s['probability'] * (100 * (((s['price_low']/2 + s['price_high']/2) / price) ** .2 - 1))
        for s in scenarios)
    preview = item['support_preview']
    potential = number(preview.get('net_support', {}).get('Potential Driver'))
    groups = preview.get('groups', {})
    potential_groups = [groups.get('Potential Driver ' + sign) or {} for sign in ('Bullish', 'Bearish')]
    potential_ready = all(number(g.get('count')) is not None and g['count'] > 0
                          and number(g.get('support_points')) is not None and g['support_points'] >= 0
                          for g in potential_groups)
    if potential_ready and potential is not None:
        if not math.isclose(potential, potential_groups[0]['support_points'] - potential_groups[1]['support_points'],
                            abs_tol=1e-8, rel_tol=1e-10):
            result['missing_data'].append('Potential Net does not match the two support groups')
            result['reason'] = result['missing_data'][-1]
            return result
        result['potential_status'] = 'available'
    else:
        potential = None
    values['potential_net_support'] = potential
    components = {
        'expected_price_cagr': normalized(values['expected_cagr_pct'], minimum_return(settings), settings['expected_full_cagr']),
        'base_price_cagr': normalized(values['base_cagr_pct'], settings['base_min_cagr'], settings['base_full_cagr']),
        'core_net_support': normalized(values['core_net_support'], settings['core_min'], settings['core_full']),
        'bear_resilience': 1 - clip(values['bear_loss_pct'] / settings['bear_full_loss_pct']),
        'potential_net_adjustment': clip(potential / settings['potential_full'], -1, 1) if potential is not None else 0.0,
    }
    contributions = {key: value * settings[WEIGHTS[key]] for key, value in components.items()}
    score = clip(sum(contributions.values()))
    rating = details['rating']
    owned_quantity = number(item.get('owned_share_quantity'))
    owned = abs(owned_quantity) > 0 if owned_quantity is not None else (number(item.get('current_position_weight')) or 0) > 0
    gates = [
        {'name': 'Return above reserve hurdle', 'value': values['expected_cagr_pct'],
         'threshold': minimum_return(settings), 'passed': values['expected_cagr_pct'] >= minimum_return(settings) - 1e-10},
        {'name': 'Base return', 'value': values['base_cagr_pct'], 'threshold': settings['base_min_cagr'],
         'passed': values['base_cagr_pct'] >= settings['base_min_cagr'] - 1e-10},
        {'name': 'Bear midpoint loss limit', 'value': values['bear_loss_pct'], 'threshold': settings['max_bear_loss_pct'],
         'passed': values['bear_loss_pct'] <= settings['max_bear_loss_pct'] + 1e-10},
        {'name': 'Score above threshold', 'value': score, 'threshold': settings['score_threshold'],
         'passed': score > settings['score_threshold']},
        {'name': 'Purchase rating or owned Hold', 'value': rating, 'threshold': 'Purchase rating or owned Hold',
         'passed': rating in BUY_RATINGS or rating == 'Hold' and owned},
    ]
    loss_cap = settings['bear_low_loss_budget_pct'] / max(values['bear_low_loss_fraction'], .10)
    cap = min(settings['max_single_stock_pct'], loss_cap)
    cap_reason = 'Bear-low loss budget' if loss_cap < settings['max_single_stock_pct'] else 'Maximum single-stock weight'
    if rating == 'Speculative Buy' and settings['speculative_stock_cap_pct'] < cap:
        cap, cap_reason = settings['speculative_stock_cap_pct'], 'Speculative Buy individual limit'
    before_frontier = score
    eligible = all(g['passed'] for g in gates)
    # These three gates constrain allocation only. Frontier cannot change their
    # original values or rescue allocation eligibility after boosting the score.
    allocation_only_gates = {'Base return', 'Bear midpoint loss limit', 'Score above threshold'}
    frontier_allowed = all(g['passed'] for g in gates if g['name'] not in allocation_only_gates)
    reason = ('; '.join(g['name'] for g in gates
                        if g['name'] not in allocation_only_gates and not g['passed']) if not frontier_allowed else
              'No Frontier Score' if frontier == 0 else
              'Configured max boost is zero' if maximum == 0 else 'Applied')
    factor = 1.0
    if frontier_allowed and frontier > 0 and maximum > 0:
        factor = 1 + maximum / 100 * frontier / 5
        score = clip(score * factor)
        if score == before_frontier:
            reason = 'Clamped at maximum Linear Score'
    result.update(linear_score_before_frontier_boost=before_frontier,
                  frontier_optionality_boost_factor=factor,
                  frontier_optionality_applied=score > before_frontier,
                  frontier_optionality_applied_reason=reason)
    result.update(status='ready', score=score, cap=cap, cap_reason=cap_reason, rating=rating,
                  buy_allowed=rating in BUY_RATINGS, eligible=eligible,
                  components=components, contributions=contributions, inputs=values, gates=gates,
                  settings=settings, stale_overlay_internal_fallback=bool(item.get('final_scenario_stale')) and internal_fallback)
    result['reason'] = '; '.join(g['name'] for g in gates if not g['passed']) or 'Eligible for Linear v2 sizing'
    return result


def allocate_linear_v2(evaluations, *, settings=None, target_total=100.0):
    """Proportional score-excess allocation with individual and group limits."""
    settings = validate_linear_settings_v2(settings)
    if number(target_total) is None or not 0 <= target_total <= 100:
        raise ValueError('Target capacity must be between zero and 100%')
    rows = []
    for evaluation in evaluations:
        row = dict(evaluation)
        row.update(target_before_reserve=0.0, group_cap_applied=False)
        score = number(row.get('score'))
        excess = max(0.0, score - settings['score_threshold']) if score is not None and row.get('eligible') else 0.0
        row['allocation_weight'] = excess ** settings['allocation_power']
        rows.append(row)

    def distribute(group, budget):
        for row in group:
            row['target_before_reserve'] = 0.0
        active = [r for r in group if r['allocation_weight'] > 0]
        while active and budget > 1e-10:
            total = sum(r['allocation_weight'] for r in active)
            capped = [r for r in active if budget * r['allocation_weight'] / total > r['cap'] + 1e-10]
            if not capped:
                for row in active:
                    row['target_before_reserve'] = budget * row['allocation_weight'] / total
                break
            for row in capped:
                row['target_before_reserve'] = row['cap']
                budget -= row['cap']
            active = [r for r in active if r not in capped]

    distribute(rows, target_total)
    speculative = [r for r in rows if r.get('rating') == 'Speculative Buy']
    group_cap = min(target_total, settings['speculative_group_cap_pct'])
    if sum(r['target_before_reserve'] for r in speculative) > group_cap + 1e-10:
        distribute(speculative, group_cap)
        for row in speculative:
            row['group_cap_applied'] = row['allocation_weight'] > 0
        distribute([r for r in rows if r.get('rating') != 'Speculative Buy'], target_total - group_cap)
    return rows

