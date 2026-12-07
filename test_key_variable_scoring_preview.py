import unittest

from key_variable_scoring_preview import (
    FIVE_YEAR_OUTCOME_V2,
    SUPPORT_CALCULATION_V2,
    calculate_key_variable_support_preview,
)


def variable(kind, category, confidence, importance):
    return {"variable_type": kind, "driver_category": category,
            "confidence": confidence, "importance": importance,
            "score_methodology": FIVE_YEAR_OUTCOME_V2}


class KeyVariableScoringPreviewTests(unittest.TestCase):
    def preview(self, variables):
        return calculate_key_variable_support_preview(variables, methodology_version=FIVE_YEAR_OUTCOME_V2)

    def test_neutral_and_contrary_scores_do_not_dilute_support(self):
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
        self.assertEqual(bull["support_points"], 0.6)
        self.assertEqual(bull["raw_weighted_confidence"], 5)
        self.assertEqual(result["net_support"]["Core Driver"], 0)
        self.assertIsNone(result["net_support"]["Potential Driver"])
        self.assertEqual([v["support"] for v in result["variables"][:3]], [3, 0, 0])
        self.assertEqual(result["support_calculation_version"], SUPPORT_CALCULATION_V2)

    def test_adding_neutral_bear_does_not_improve_net(self):
        data = [variable("Bullish", "Potential Driver", 5, 8),
                variable("Bearish", "Potential Driver", 6, 8)]
        before = self.preview(data)
        after = self.preview(data + [variable("Bearish", "Potential Driver", 5, 6)])
        self.assertEqual(before["net_support"]["Potential Driver"], -0.8)
        self.assertEqual(after["net_support"]["Potential Driver"], -0.8)
        self.assertEqual(after["groups"]["Potential Driver Bearish"]["importance_total"], 14)

    def test_additional_supported_bear_cannot_improve_net(self):
        data = [variable("Bullish", "Core Driver", 5, 8),
                variable("Bearish", "Core Driver", 9, 10)]
        before = self.preview(data)["net_support"]["Core Driver"]
        after = self.preview(data + [variable("Bearish", "Core Driver", 6, 1)])["net_support"]["Core Driver"]
        self.assertEqual(before, -4)
        self.assertEqual(after, -4.1)

    def test_more_supported_bull_or_greater_importance_cannot_reduce_net(self):
        base = [variable("Bullish", "Core Driver", 7, 4),
                variable("Bearish", "Core Driver", 7, 4)]
        self.assertEqual(self.preview(base)["net_support"]["Core Driver"], 0)
        extra = self.preview(base + [variable("Bullish", "Core Driver", 6, 8)])
        self.assertEqual(extra["net_support"]["Core Driver"], 0.8)
        heavier = self.preview([variable("Bullish", "Core Driver", 7, 8), base[1]])
        self.assertEqual(heavier["net_support"]["Core Driver"], 0.8)

    def test_bearish_support_is_independent_of_bullish_support(self):
        result = self.preview([variable("Bullish", "Core Driver", 5, 7),
                               variable("Bearish", "Core Driver", 8, 7)])
        self.assertEqual(result["net_support"]["Core Driver"], -2.1)

    def test_tenths_and_potential_category(self):
        result = self.preview([variable("Bullish", "Potential Driver", 6.3, 8.5),
                               variable("Bearish", "Potential Driver", 4.2, 8.5)])
        self.assertAlmostEqual(result["net_support"]["Potential Driver"], 1.105)
        self.assertEqual(result["methodology_version"], FIVE_YEAR_OUTCOME_V2)

    def test_preview_preserves_single_merged_and_new_variable_lineage(self):
        single = {**variable("Bullish", "Core Driver", 6, 9),
                  "source_variable_ids": [12505]}
        merged = {**variable("Bearish", "Core Driver", 7, 8),
                  "source_variable_ids": [12547, 12548]}
        new = {**variable("Bullish", "Potential Driver", 5, 7),
               "source_variable_ids": []}
        legacy = {**variable("Bearish", "Potential Driver", 5, 7),
                  "source_variable_id": 12400}
        before = self.preview([single, merged, new, legacy])
        self.assertEqual(
            [(row["source_variable_id"], row["source_variable_ids"])
             for row in before["variables"]],
            [(12505, [12505]), (None, [12547, 12548]),
             (None, []), (12400, [12400])],
        )
        self.assertAlmostEqual(before["net_support"]["Core Driver"], -0.7)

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
