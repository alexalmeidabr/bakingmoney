import math
import unittest
from copy import deepcopy

from test_rating_model_v2 import inputs

try:
    import linear_model_v2 as model
except ImportError:
    model = None


def candidate(symbol='TEST', **overrides):
    data = inputs(expected=220, base=200, bear=60)
    data.update(symbol=symbol, score_methodology='five_year_outcome_v2_2026_12_07',
                analysis_version_id=42, owned_share_quantity=0, current_position_weight=0)
    data['effective_scenarios'] = data.pop('scenarios')
    data.update(overrides)
    return data


class LinearV2ModelTests(unittest.TestCase):
    def evaluate(self, item=None, settings=None):
        self.assertIsNotNone(model, 'Implement the approved Linear v2 calculator')
        return model.evaluate_linear_v2(item or candidate(), settings=settings)

    def test_literal_score_and_price_based_loss_cap(self):
        result = self.evaluate()
        expected_cagr = 100 * (2.2 ** .2 - 1)
        base_cagr = 100 * (2 ** .2 - 1)
        expected = .4 * (expected_cagr - 5.7) / 19.3 + .2 * base_cagr / 20 + .25 * 5.5 / 6 + .1 * .5
        self.assertAlmostEqual(result['score'], expected)
        self.assertAlmostEqual(result['cap'], 7.5)
        self.assertEqual(result['rating'], 'Strong Buy')
        self.assertEqual(result['price_basis'], 100)
        self.assertEqual(result['version_id'], 42)

    def test_neutral_core_and_optional_missing_potential(self):
        item = candidate()
        item['support_preview']['groups']['Core Driver Bullish']['support_points'] = .5
        item['support_preview']['net_support']['Core Driver'] = 0
        x = self.evaluate(item)
        self.assertEqual(x['components']['core_net_support'], .5)
        self.assertEqual(x['components']['potential_net_adjustment'], 0)
        self.assertEqual(x['potential_status'], 'unavailable')

    def test_signed_optional_adjustment_is_bounded_without_weight_renormalization(self):
        item = candidate()
        baseline = self.evaluate(item)['score']
        for net, expected in [(-8, -.05), (-1, -.025), (0, 0), (1, .025), (8, .05)]:
            data = deepcopy(item)
            data['support_preview']['groups'].update({
                'Potential Driver Bullish': {'count': 1, 'support_points': max(0, net)},
                'Potential Driver Bearish': {'count': 1, 'support_points': max(0, -net)},
            })
            data['support_preview']['net_support']['Potential Driver'] = net
            self.assertAlmostEqual(self.evaluate(data)['score'] - baseline, expected)

    def test_invalid_or_incompatible_data_is_pending_not_zero(self):
        for change in [dict(current_price=math.inf), dict(score_methodology='legacy_directional_v1'),
                       dict(support_preview={}), dict(effective_scenarios=[]), dict(expected_price=None)]:
            result = self.evaluate(candidate(**change))
            self.assertEqual(result['status'], 'pending_data')
            self.assertIsNone(result['score'])
            self.assertFalse(result['eligible'])

    def test_rating_recomputed_on_the_current_price_and_old_modifiers_ignored(self):
        result = self.evaluate(candidate(current_price=200, rating='Strong Buy', frontier_optionality_score=5))
        self.assertEqual(result['rating'], 'Hold')
        self.assertLess(result['inputs']['expected_cagr_pct'], 5.7)
        self.assertFalse(result['eligible'])
        self.assertAlmostEqual(self.evaluate(candidate(frontier_optionality_score=5))['score'], self.evaluate()['score'] * 1.10)

    def test_frontier_multiplier_defaults_current_parameter_and_diagnostics(self):
        baseline = self.evaluate()['score']
        for maximum in (0, 10, 15, 20):
            for frontier in (0, 0.5, 2.5, 5):
                result = model.evaluate_linear_v2(candidate(frontier_optionality_score=frontier),
                                                  frontier_max_boost_pct=maximum)
                self.assertAlmostEqual(result['score'], min(1, baseline * (1 + maximum/100*frontier/5)))
                self.assertEqual(result['linear_score_before_frontier_boost'], baseline)
                self.assertEqual(result['gates'][3]['value'], baseline)
        self.assertEqual(self.evaluate(candidate(frontier_optionality_score=None))['score'], baseline)
        for invalid in (-1, 5.1, math.inf, math.nan, True, 'invalid'):
            with self.assertRaises(ValueError):
                self.evaluate(candidate(frontier_optionality_score=invalid))
        for invalid in (-1, 20.1, math.nan, True):
            with self.assertRaises(ValueError):
                model.evaluate_linear_v2(candidate(), frontier_max_boost_pct=invalid)

    def test_frontier_boosts_below_threshold_without_rescuing_allocation(self):
        baseline = self.evaluate()['score']
        for threshold in (baseline, baseline + .01):
            result = self.evaluate(candidate(frontier_optionality_score=5), {'score_threshold': threshold})
            self.assertFalse(result['eligible'])
            self.assertAlmostEqual(result['score'], baseline * 1.10)
            self.assertTrue(result['frontier_optionality_applied'])
            self.assertEqual(result['gates'][3]['value'], baseline)
            self.assertEqual(model.allocate_linear_v2([result], settings={'score_threshold': threshold})[0]['allocation_weight'], 0)
        for changes in (dict(current_price=200), dict(score_methodology='legacy_directional_v1'),
                        dict(effective_scenarios=[])):
            result = self.evaluate(candidate(frontier_optionality_score=5, **changes))
            self.assertFalse(result['eligible'])
            self.assertFalse(result['frontier_optionality_applied'])

    def test_base_and_bear_failures_do_not_block_frontier(self):
        for overrides in ({'base': 90}, {'bear': 10}):
            data = inputs(**overrides)
            item = candidate(owned_share_quantity=1)
            item.update(data)
            item['effective_scenarios'] = item.pop('scenarios')
            before = self.evaluate(item)
            item['frontier_optionality_score'] = 5
            after = self.evaluate(item)
            self.assertFalse(after['eligible'])
            self.assertTrue(after['frontier_optionality_applied'])
            self.assertAlmostEqual(after['score'], before['score'] * 1.10)
            self.assertEqual(after['gates'], before['gates'])
            self.assertEqual(model.allocate_linear_v2([after])[0]['allocation_weight'], 0)

    def test_frontier_saturation_and_valid_internal_fallback(self):
        result = self.evaluate(candidate(frontier_optionality_score=5, current_price=20))
        self.assertEqual(result['score'], 1)
        result = self.evaluate(candidate(frontier_optionality_score=5, final_scenario_stale=True,
                                         effective_scenario_source='internal_scenarios'))
        self.assertTrue(result['stale_overlay_internal_fallback'])
        self.assertTrue(result['frontier_optionality_applied'])

    def test_hold_retention_requires_ownership_and_never_grants_purchase(self):
        item = candidate()
        # 9% annualized return yields Hold, but can retain a scored owned position.
        item['current_price'] = 220 / 1.09 ** 5
        x = self.evaluate(item)
        self.assertEqual(x['rating'], 'Hold')
        self.assertFalse(x['eligible'])
        item.update(owned_share_quantity=10, current_position_weight=5)
        x = self.evaluate(item)
        self.assertTrue(x['eligible'])
        self.assertFalse(x['buy_allowed'])

    def test_zero_terminal_prices_are_valid_total_loss_outcomes(self):
        item = candidate()
        item['effective_scenarios'][0].update(price_low=0, price_high=0)
        item['expected_price'] = 205
        x = self.evaluate(item)
        self.assertEqual(x['status'], 'ready')
        self.assertEqual(x['inputs']['bear_loss_pct'], 100)
        self.assertFalse(x['eligible'])

    def test_settings_validate_ranges_finiteness_and_derived_return_floor(self):
        self.assertIsNotNone(model)
        settings = model.validate_linear_settings_v2({'reserve_benchmark_yield_pct': 4.5})
        self.assertAlmostEqual(model.minimum_return(settings), 6.5)
        for changes in [{'core_full': -3}, {'potential_full': 0}, {'score_threshold': 1},
                        {'allocation_power': 0}, {'max_single_stock_pct': 101},
                        {'bear_low_loss_budget_pct': -1}, {'expected_weight': math.nan},
                        {'expected_weight': .9}, {'unknown': 1}, {'reserve_benchmark_yield_pct': 24}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                model.validate_linear_settings_v2(changes)

    def test_individual_and_group_caps_leave_residual_capacity(self):
        self.assertIsNotNone(model)
        items = []
        for i in range(6):
            item = candidate(str(i))
            item['effective_scenarios'][0].update(price_low=25, price_high=25)
            item['expected_price'] = 211.25
            items.append(self.evaluate(item))
        targets = model.allocate_linear_v2(items)
        self.assertAlmostEqual(sum(x['target_before_reserve'] for x in targets), 10)
        self.assertTrue(all(x['target_before_reserve'] <= 3 for x in targets))
        self.assertTrue(all(x['group_cap_applied'] for x in targets))

    def test_score_excess_sizes_proportionally_and_removes_zero_targets(self):
        self.assertIsNotNone(model)
        data = [dict(symbol='A', score=.8, eligible=True, cap=100, rating='Buy', status='ready'),
                dict(symbol='B', score=.55, eligible=True, cap=100, rating='Buy', status='ready'),
                dict(symbol='C', score=.3, eligible=True, cap=100, rating='Buy', status='ready')]
        targets = model.allocate_linear_v2(data)
        self.assertAlmostEqual(targets[0]['target_before_reserve'], 200/3)
        self.assertAlmostEqual(targets[1]['target_before_reserve'], 100/3)
        self.assertEqual(targets[2]['target_before_reserve'], 0)


if __name__ == '__main__':
    unittest.main()
