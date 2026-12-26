import copy
import unittest
from publication_qc import validate


def snapshot():
    game = {"sport": "ncaaf", "event_id": "1", "data_quality_badge": "good",
            "proj": {"home_score": 30, "away_score": 27, "margin_home": 3, "total": 57, "home_win_prob": .6},
            "markets": [{"market": "total", "model": {"prob_a": .7, "prob_b": .3},
                         "consensus": {"line": 48.5, "fair_prob_a": .5, "fair_prob_b": .5}}]}
    pro = copy.deepcopy(game)
    pro.update(sport="nba", data_quality_badge="stale")
    pro["markets"][0]["model"] = {"prob_a": .3, "prob_b": .7}
    return {"meta": {"total_probability_order": "under_over"}, "slate": [game, pro]}


class PublicationTests(unittest.TestCase):
    def test_mixed_orders_and_counts(self):
        result = validate(snapshot())
        self.assertEqual(result["meta"]["data_quality"], {"games": 2, "degraded": 0, "stale_quotes": 1, "missing_odds": 0})

    def test_reversed_college_rejected(self):
        d = snapshot()
        d["slate"][0]["markets"][0]["model"] = {"prob_a": .3, "prob_b": .7}
        with self.assertRaisesRegex(ValueError, "reversed"):
            validate(d)

    def test_invalid_probs_and_scores(self):
        for change in ("prob", "sum", "score", "duplicate"):
            with self.subTest(change=change):
                d = snapshot()
                g = d["slate"][0]
                if change == "prob":
                    g["markets"][0]["model"]["prob_a"] = 1.1
                elif change == "sum":
                    g["markets"][0]["model"]["prob_b"] = .4
                elif change == "score":
                    g["proj"]["home_score"] = 31
                else:
                    d["slate"].append(g)
                with self.assertRaises(ValueError):
                    validate(d)

    def test_missing_data_allowed(self):
        d = snapshot()
        d["slate"][0]["proj"] = {}
        d["slate"][0]["markets"] = []
        d["slate"][0]["data_quality_badge"] = "missing_odds"
        self.assertEqual(validate(d)["meta"]["data_quality"]["missing_odds"], 1)


if __name__ == "__main__":
    unittest.main()
