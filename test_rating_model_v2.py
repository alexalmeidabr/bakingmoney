import math
import unittest
from copy import deepcopy

try:
    from rating_model_v2 import evaluate_rating_v2, validate_rating_settings_v2
except ImportError:
    evaluate_rating_v2 = validate_rating_settings_v2 = None


def inputs(expected=220, base=200, bear=60, bull_support=3, bear_support=.5):
    # Literal Bear/Base/Bull prices with equal ranges; explicit probabilities
    # reproduce the expected value without relying on the production helper.
    bull = (expected - .25 * bear - .5 * base) / .25
    return dict(current_price=100, expected_price=expected,
                scenarios=[{'scenario_name': name, 'price_low': price, 'price_high': price, 'probability': prob}
                           for name, price, prob in [('Bear', bear, .25), ('Base', base, .5), ('Bull', bull, .25)]],
                support_preview={'methodology_version': 'five_year_outcome_v2_2026_12_07',
                                 'support_calculation_version': 'additive_support_v2_2026_12_07',
                                 'groups': {'Core Driver Bullish': {'count': 1, 'support_points': bull_support},
                                            'Core Driver Bearish': {'count': 1, 'support_points': bear_support}},
                                 'net_support': {'Core Driver': bull_support - bear_support, 'Potential Driver': None}})


class RatingModelV2Tests(unittest.TestCase):
    def evaluate(self, **kw):
        self.assertIsNotNone(evaluate_rating_v2, 'The approved v2 evaluator must be implemented')
        return evaluate_rating_v2(**kw)

    def test_return_and_risk_classify_all_six_ratings(self):
        cases = [
            ({}, 'Strong Buy'),
            ({'expected': 180, 'base': 175, 'bull_support': .8, 'bear_support': 1.4}, 'Buy'),
            ({'bear': 25}, 'Speculative Buy'),
            ({'expected': 130, 'base': 130}, 'Hold'),
            ({'expected': 95, 'base': 90, 'bear': 40}, 'Sell'),
            ({'expected': 80, 'base': 80, 'bear': 25, 'bull_support': .5, 'bear_support': 3}, 'Strong Sell'),
        ]
        for overrides, want in cases:
            with self.subTest(want=want):
                result = self.evaluate(**inputs(**overrides))
                self.assertEqual(result['rating'], want)
                self.assertEqual(result['status'], 'rated')
                self.assertEqual(result['horizon_years'], 5)

    def test_base_tail_dependence_blocks_high_expected_return_and_positive_core(self):
        result = self.evaluate(**inputs(base=120, bear=15))
        self.assertEqual(result['rating'], 'Hold')
        self.assertAlmostEqual(result['inputs']['bear_return_pct'], -85)

    def test_ordinary_buy_does_not_require_positive_core_or_any_potential_group(self):
        result = self.evaluate(**inputs(expected=210, base=200, bear=85, bull_support=0, bear_support=.9))
        self.assertEqual(result['rating'], 'Buy')

    def test_negative_return_is_sell_even_with_positive_core(self):
        self.assertEqual(self.evaluate(**inputs(expected=95, base=90, bear=40))['rating'], 'Sell')

    def test_low_positive_return_needs_both_adverse_support_gates(self):
        for bull, bear, want in [(0, 1, 'Sell'), (1, 1.4, 'Hold'), (0, .6, 'Hold')]:
            self.assertEqual(self.evaluate(**inputs(expected=110, base=110, bear=40, bull_support=bull, bear_support=bear))['rating'], want)

    def test_invalid_missing_stale_or_mixed_data_never_falls_back_to_hold(self):
        cases = []
        for field in ('current_price', 'expected_price'):
            for value in (None, float('nan'), float('inf'), -1, True):
                case = inputs(); case[field] = value; cases.append(case)
        case = inputs(); case['final_scenario_stale'] = True; cases.append(case)
        case = inputs(); case['scenarios'] = case['scenarios'][:2]; cases.append(case)
        case = inputs(); case['scenarios'].append(deepcopy(case['scenarios'][0])); cases.append(case)
        case = inputs(); case['scenarios'][0]['probability'] = .8; cases.append(case)
        case = inputs(); case['scenarios'][0]['price_low'] = 999; cases.append(case)
        case = inputs(); case['support_preview']['methodology_version'] = 'legacy_directional_v1'; cases.append(case)
        case = inputs(); case['support_preview']['support_calculation_version'] = 'old'; cases.append(case)
        case = inputs(); case['support_preview']['groups']['Core Driver Bearish']['support_points'] = None; cases.append(case)
        case = inputs(); case['support_preview']['net_support']['Core Driver'] = 99; cases.append(case)
        case = inputs(); case['expected_price'] = 400; cases.append(case)
        for case in cases:
            with self.subTest(case=case):
                result = self.evaluate(**case)
                self.assertEqual(result['rating'], 'Pending data')
                self.assertTrue(result['missing_data'])

    def test_total_loss_and_zero_expected_price_are_valid_sell_inputs(self):
        case = inputs(expected=0, base=0, bear=0, bull_support=0, bear_support=3)
        self.assertEqual(self.evaluate(**case)['rating'], 'Strong Sell')

    def test_diagnostics_include_each_gate_threshold_and_unrounded_distance(self):
        result = self.evaluate(**inputs())
        self.assertTrue(result['candidates'])
        candidate = next(c for c in result['candidates'] if c['rating'] == 'Strong Buy')
        gate = next(g for g in candidate['gates'] if g['metric'] == 'core_net_support')
        self.assertEqual(gate['threshold'], 1.5)
        self.assertEqual(gate['value'], 2.5)
        self.assertEqual(gate['margin'], 1)
        self.assertTrue(gate['passed'])

    def test_custom_settings_are_versioned_and_do_not_mutate_defaults(self):
        case = inputs(expected=180, base=175, bull_support=.8, bear_support=1.4)
        self.assertEqual(self.evaluate(**case, settings={'buy_min_core_net': 0})['rating'], 'Hold')
        self.assertEqual(self.evaluate(**case)['rating'], 'Buy')

    def test_exact_purchase_boundaries_are_inclusive_without_display_rounding(self):
        cases = [
            ({'expected': 201.13571875, 'base': 161.051, 'bear': 50, 'bull_support': 2, 'bear_support': .5}, 'Strong Buy'),
            ({'expected': 161.051, 'base': 146.93280768, 'bear': 40, 'bull_support': 0, 'bear_support': 1}, 'Buy'),
            ({'expected': 201.13571875, 'base': 127.62815625, 'bear': 20, 'bull_support': 0, 'bear_support': 2}, 'Speculative Buy'),
        ]
        for case, want in cases:
            with self.subTest(want=want):
                self.assertEqual(self.evaluate(**inputs(**case))['rating'], want)
        below = dict(cases[1][0], expected=161.051 - .000001)
        self.assertEqual(self.evaluate(**inputs(**below))['rating'], 'Hold')
        below = dict(cases[2][0], bear=20 - .000001)
        self.assertEqual(self.evaluate(**inputs(**below))['rating'], 'Hold')

    def test_low_return_sell_threshold_is_strict(self):
        case = inputs(expected=100 * 1.037 ** 5, base=120, bear=40, bull_support=0, bear_support=1)
        self.assertEqual(self.evaluate(**case)['rating'], 'Hold')
        case = inputs(expected=100 * 1.037 ** 5 - .000001, base=120, bear=40, bull_support=0, bear_support=1)
        self.assertEqual(self.evaluate(**case)['rating'], 'Sell')

    def test_settings_reject_unknown_nonfinite_bool_and_inverted_tiers(self):
        self.assertIsNotNone(validate_rating_settings_v2)
        for bad in ({'unknown': 1}, {'buy_min_expected_cagr': math.nan}, {'buy_min_core_net': True},
                    {'buy_max_bear_loss': 101}, {'strong_buy_min_expected_cagr': 5},
                    {'buy_min_core_net': -3}, {'buy_min_base_cagr': 20}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_rating_settings_v2(bad)


if __name__ == '__main__':
    unittest.main()
