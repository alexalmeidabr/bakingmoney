import unittest

from key_variable_scoring_preview import (
    FIVE_YEAR_OUTCOME_V2,
    calculate_key_variable_support_preview,
)


def variable(kind, category, confidence, importance):
    return {"variable_type": kind, "driver_category": category,
            "confidence": confidence, "importance": importance,
            "score_methodology": FIVE_YEAR_OUTCOME_V2}


class KeyVariableScoringPreviewTests(unittest.TestCase):
    def preview(self, variables):
        return calculate_key_variable_support_preview(variables, methodology_version=FIVE_YEAR_OUTCOME_V2)

    def test_neutral_and_contrary_scores_stay_in_denominator(self):
        data = [
            variable("Bullish", "Core Driver", 8, 2),
            variable("Bullish", "Core Driver", 5, 2),
            variable("Bullish", "Core Driver", 2, 2),
            variable("Bearish", "Core Driver", 7, 3),
        ]
        result = self.preview(data)
        bull = result["groups"]["Core Driver Bullish"]
        self.assertEqual(bull["weighted_support_numerator"], 6)
        self.assertEqual(bull["importance_total"], 6)
        self.assertEqual(bull["weighted_support"], 1)
        self.assertEqual(bull["raw_weighted_confidence"], 5)
        self.assertEqual(result["net_support"]["Core Driver"], -1)
        self.assertIsNone(result["net_support"]["Potential Driver"])
        self.assertEqual([v["support"] for v in result["variables"][:3]], [3, 0, 0])

    def test_bearish_support_is_independent_of_bullish_support(self):
        result = self.preview([variable("Bullish", "Core Driver", 5, 7),
                               variable("Bearish", "Core Driver", 8, 7)])
        self.assertEqual(result["net_support"]["Core Driver"], -3)

    def test_tenths_and_potential_category(self):
        result = self.preview([variable("Bullish", "Potential Driver", 6.3, 8.5),
                               variable("Bearish", "Potential Driver", 4.2, 8.5)])
        self.assertAlmostEqual(result["net_support"]["Potential Driver"], 1.3)
        self.assertEqual(result["methodology_version"], FIVE_YEAR_OUTCOME_V2)

    def test_rejects_untagged_legacy_and_invalid_new_scores(self):
        for bad in [
            {**variable("Bullish", "Core Driver", 5, 8), "score_methodology": "legacy"},
            {**variable("Bullish", "Core Driver", 5, 8), "confidence": 0},
            {**variable("Bullish", "Core Driver", 5, 8), "importance": 0},
            {**variable("Bullish", "Core Driver", 5.01, 8)},
            {**variable("Bullish", "Core Driver", 5, 8), "driver_category": "Unknown"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preview([bad])
        with self.assertRaises(ValueError):
            calculate_key_variable_support_preview([], methodology_version="legacy")


if __name__ == "__main__":
    unittest.main()
