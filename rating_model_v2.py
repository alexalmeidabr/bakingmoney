"""Versioned five-year ratings; deliberately independent of portfolio allocation."""

import math
from numbers import Real

from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2, SUPPORT_CALCULATION_V2


RATING_MODEL_V2 = 'rating_v2_2026_12_16'
HORIZON_YEARS = 5
DEFAULT_RATING_SETTINGS_V2 = {
    'strong_buy_min_expected_cagr': 15.0,
    'strong_buy_min_core_net': 1.5,
    'strong_buy_min_core_bull_support': 2.0,
    'strong_buy_min_base_cagr': 10.0,
    'strong_buy_max_bear_loss': 50.0,
    'buy_min_expected_cagr': 10.0,
    'buy_min_core_net': -1.0,
    'buy_min_base_cagr': 8.0,
    'buy_max_bear_loss': 60.0,
    'speculative_buy_min_expected_cagr': 15.0,
    'speculative_buy_min_core_net': -2.0,
    'speculative_buy_min_base_cagr': 5.0,
    'speculative_buy_max_bear_loss': 80.0,
    'strong_sell_max_expected_cagr': 0.0,
    'strong_sell_max_core_net': -2.0,
    'strong_sell_min_core_bear_support': 2.0,
    'sell_max_expected_cagr': 0.0,
    'sell_low_return_threshold': 3.7,
    'sell_max_core_net': -.5,
    'sell_min_core_bear_support': 1.0,
}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def validate_rating_settings_v2(settings=None):
    """Merge a partial configuration into defaults, rejecting invalid tier order."""
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('rating_settings_v2 must be an object')
    result = dict(DEFAULT_RATING_SETTINGS_V2)
    for key, raw in (settings or {}).items():
        if key not in result:
            raise ValueError(f'Unknown v2 rating setting: {key}')
        value = _number(raw)
        if value is None:
            raise ValueError(f'{key} must be a finite number')
        if key.endswith('max_bear_loss'):
            lower, upper = 0, 100
        elif key.endswith('_support'):
            lower, upper = 0, 10000
        elif 'cagr' in key or key == 'sell_low_return_threshold':
            lower, upper = -100, 10000
        else:
            lower, upper = -10000, 10000
        if not lower <= value <= upper:
            raise ValueError(f'{key} must be between {lower} and {upper}')
        result[key] = value
    for keys, ascending in [
        (('strong_buy_min_expected_cagr', 'buy_min_expected_cagr'), False),
        (('speculative_buy_min_expected_cagr', 'buy_min_expected_cagr'), False),
        (('strong_buy_min_core_net', 'buy_min_core_net', 'speculative_buy_min_core_net'), False),
        (('strong_buy_min_base_cagr', 'buy_min_base_cagr', 'speculative_buy_min_base_cagr'), False),
        (('strong_buy_max_bear_loss', 'buy_max_bear_loss', 'speculative_buy_max_bear_loss'), True),
        (('strong_sell_max_core_net', 'sell_max_core_net'), True),
        (('strong_sell_max_expected_cagr', 'sell_max_expected_cagr'), True),
    ]:
        values = [result[k] for k in keys]
        if values != sorted(values, reverse=not ascending):
            raise ValueError('Inconsistent v2 rating tiers: ' + ', '.join(keys))
    if not result['sell_max_expected_cagr'] < result['sell_low_return_threshold'] < result['buy_min_expected_cagr']:
        raise ValueError('Sell thresholds must be ordered below the Buy return hurdle')
    return result


def evaluate_rating_v2(*, current_price, expected_price, scenarios, support_preview,
                       final_scenario_stale=False, settings=None):
    """Explain a derived rating from one coherent effective five-year valuation.

    Prices, probabilities and support are never written or changed. Potential
    groups are intentionally not prerequisites. Missing inputs fail closed.
    """
    settings = validate_rating_settings_v2(settings)
    result = {'rating': 'Pending data', 'status': 'pending_data',
              'model_version': RATING_MODEL_V2, 'horizon_years': HORIZON_YEARS,
              'support_calculation_version': SUPPORT_CALCULATION_V2,
              'settings': settings, 'inputs': {}, 'missing_data': [], 'candidates': []}
    errors = result['missing_data']
    price, expected = _number(current_price), _number(expected_price)
    if price is None or price <= 0:
        errors.append('A finite positive current-price basis is required')
    if expected is None or expected < 0:
        errors.append('A finite nonnegative effective expected price is required')
    if final_scenario_stale:
        errors.append('The final scenario overlay is stale')
    preview = support_preview if isinstance(support_preview, dict) else {}
    if preview.get('status') == 'invalid_data':
        errors.extend('Invalid saved key-variable score: ' + str(error)
                      for error in preview.get('validation_errors', []))
    if preview.get('methodology_version') != FIVE_YEAR_OUTCOME_V2:
        errors.append('Five-year outcome v2 scoring is required')
    if preview.get('support_calculation_version') != SUPPORT_CALCULATION_V2:
        errors.append('The additive v2 support calculation is required')
    groups = preview.get('groups')
    groups = groups if isinstance(groups, dict) else {}
    points = {}
    for kind in ('Bullish', 'Bearish'):
        group = groups.get('Core Driver ' + kind)
        group = group if isinstance(group, dict) else {}
        value = _number(group.get('support_points'))
        count = _number(group.get('count'))
        if value is None or value < 0 or count is None or count <= 0 or not count.is_integer():
            errors.append(f'A populated Core {kind} support group is required')
        points[kind] = value
    nets = preview.get('net_support')
    net = _number(nets.get('Core Driver')) if isinstance(nets, dict) else None
    if net is None or (all(v is not None for v in points.values()) and not math.isclose(
            net, points['Bullish'] - points['Bearish'], abs_tol=1e-8, rel_tol=1e-10)):
        errors.append('Core Net must match the two Core support groups')
    by_name = {}
    if not isinstance(scenarios, list):
        errors.append('Effective Bear, Base and Bull scenarios are required')
    else:
        for scenario in scenarios:
            if not isinstance(scenario, dict):
                errors.append('Each effective scenario must be an object')
                continue
            name = scenario.get('scenario_name', scenario.get('name'))
            low, high, probability = [_number(scenario.get(k)) for k in ('price_low', 'price_high', 'probability')]
            if (name not in ('Bear', 'Base', 'Bull') or name in by_name
                    or low is None or high is None or not 0 <= low <= high
                    or probability is None or not 0 <= probability <= 1):
                errors.append('Effective scenarios must be unique, finite, ordered ranges with probabilities from 0 to 1')
                continue
            by_name[name] = {'midpoint': low / 2 + high / 2, 'probability': probability}
        if set(by_name) != {'Bear', 'Base', 'Bull'}:
            errors.append('All three effective scenarios are required')
        elif not math.isclose(sum(s['probability'] for s in by_name.values()), 1, abs_tol=1e-6):
            errors.append('Effective scenario probabilities must sum to 1')
        else:
            midpoints = [by_name[k]['midpoint'] for k in ('Bear', 'Base', 'Bull')]
            if midpoints != sorted(midpoints):
                errors.append('Bear, Base and Bull midpoint prices must be ordered')
            calculated = sum(s['midpoint'] * s['probability'] for s in by_name.values())
            # Saved scenario prices are rounded to cents; retain that storage
            # tolerance without rounding the inputs used for rating thresholds.
            if expected is not None and not math.isclose(calculated, expected, abs_tol=.02, rel_tol=1e-7):
                errors.append('Expected price and effective scenarios do not describe the same valuation')
    if errors:
        result['reason'] = '; '.join(errors)
        return result
    try:
        values = {'current_price': price, 'effective_expected_price': expected,
                  'expected_cagr_pct': ((expected / price) ** (1 / HORIZON_YEARS) - 1) * 100,
                  'base_cagr_pct': ((by_name['Base']['midpoint'] / price) ** (1 / HORIZON_YEARS) - 1) * 100,
                  'bear_return_pct': (by_name['Bear']['midpoint'] / price - 1) * 100,
                  'bear_midpoint': by_name['Bear']['midpoint'], 'base_midpoint': by_name['Base']['midpoint'],
                  'core_net_support': net, 'core_bull_support': points['Bullish'], 'core_bear_support': points['Bearish']}
        if not all(math.isfinite(v) for v in values.values()):
            raise OverflowError
    except (OverflowError, ZeroDivisionError):
        errors.append('Price ratios exceed the supported numeric range')
        result['reason'] = errors[-1]
        return result
    result['inputs'] = values

    def gate(metric, operator, threshold):
        value = values[metric]
        equal = math.isclose(value, threshold, abs_tol=1e-10, rel_tol=0)
        # Tolerance covers floating-point exponent/subtraction error only; it
        # is much smaller than a displayed price, score or percentage increment.
        passed = ((value >= threshold or equal) if operator == '>=' else
                  (value <= threshold or equal) if operator == '<=' else (value < threshold and not equal))
        return {'metric': metric, 'operator': operator, 'threshold': threshold,
                'value': value, 'margin': value - threshold if operator == '>=' else threshold - value,
                'passed': passed}

    def candidate(label, gates, *, alternative=False):
        passed = any(g['passed'] for g in gates) if alternative else all(g['passed'] for g in gates)
        result['candidates'].append({'rating': label, 'passed': passed, 'gates': gates,
                                     'gate_mode': 'any' if alternative else 'all'})

    candidate('Strong Sell', [gate('expected_cagr_pct', '<=', settings['strong_sell_max_expected_cagr']),
                             gate('core_net_support', '<=', settings['strong_sell_max_core_net']),
                             gate('core_bear_support', '>=', settings['strong_sell_min_core_bear_support'])])
    # Two distinct Sell routes are exposed so the OR cannot hide failed gates.
    candidate('Sell', [gate('expected_cagr_pct', '<=', settings['sell_max_expected_cagr'])])
    candidate('Sell', [gate('expected_cagr_pct', '<', settings['sell_low_return_threshold']),
                      gate('core_net_support', '<=', settings['sell_max_core_net']),
                      gate('core_bear_support', '>=', settings['sell_min_core_bear_support'])])
    for label, prefix in [('Strong Buy', 'strong_buy'), ('Buy', 'buy'), ('Speculative Buy', 'speculative_buy')]:
        gates = [gate('expected_cagr_pct', '>=', settings[prefix + '_min_expected_cagr']),
                 gate('core_net_support', '>=', settings[prefix + '_min_core_net']),
                 gate('base_cagr_pct', '>=', settings[prefix + '_min_base_cagr']),
                 gate('bear_return_pct', '>=', -settings[prefix + '_max_bear_loss'])]
        if prefix == 'strong_buy':
            gates.append(gate('core_bull_support', '>=', settings['strong_buy_min_core_bull_support']))
        candidate(label, gates)
    rating = next((c['rating'] for c in result['candidates'] if c['passed']), 'Hold')
    result.update(rating=rating, status='rated', reason=(f'{rating} criteria met' if rating != 'Hold'
                  else 'Valid analysis does not meet purchase or sale criteria'))
    return result
