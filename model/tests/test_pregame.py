"""Forecasts are never remade after the start, one bad added sport can't stop the rest, and nobody gets both sides of a prop."""
import copy
import unittest
from datetime import datetime, timezone

import pregame
import price_watch
import props
import publication_qc
import soccer
from forecast_tracker import update as track

AT = lambda h, m=0: datetime(2027, 1, 2, h, m, tzinfo=timezone.utc)


def card(made, win=.5, result=None, **kw):
    return {"sport": "soccer", "event_id": "1", "start_utc": AT(15).isoformat(), "snapshot_captured_at": made.isoformat(), "status": "x", "result": result,
            "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"}, "data_quality_badge": "good", "drivers": ["Home side"],
            "proj": {"home_score": 1.5, "away_score": 1.0, "margin_home": .5, "total": 2.5, "home_win_prob": win},
            "markets": [{"market": "moneyline", "three_way": True, "model": {"prob_a": round(.75 - win, 4), "prob_draw": .25, "prob_b": win},
                         "consensus": {"fair_prob_a": .3, "fair_prob_draw": .3, "fair_prob_b": .4}}], **kw}


class PregameTest(unittest.TestCase):
    def test_the_last_card_before_the_start_survives_every_later_run(self):
        shown, final = card(AT(14), .45), {"home_score": 0, "away_score": 2}
        self.assertEqual(pregame.lock(card(AT(14, 30), .46), shown, AT(14, 30))["proj"]["home_win_prob"], .46)
        for now, result in ((AT(15, 30), None), (AT(17), final), (AT(18), final), (AT(19), final)):
            shown = pregame.lock(card(now, .1, result), shown, now)
            self.assertEqual((shown["proj"]["home_win_prob"], shown["result"], shown["snapshot_captured_at"]), (.45, result, AT(14).isoformat()))

    def test_no_forecast_is_made_up_afterwards(self):
        for old in (None, card(AT(16), .2)):
            c = pregame.lock(card(AT(18), .1, {"home_score": 0, "away_score": 2}), old, AT(18))
            self.assertEqual((set(c["proj"].values()), set(c["markets"][0]["model"].values())), ({None}, {None}))
            publication_qc.validate({"slate": [c], "meta": {}})

    def test_one_bad_soccer_card_is_left_out_but_a_bad_nba_card_still_stops(self):
        good, bad = card(AT(14)), card(AT(14)); bad["event_id"] = "2"; bad["proj"]["total"] = 9
        d = {"slate": [good, bad], "meta": {}}
        self.assertEqual((publication_qc.drop_bad(d), [c["event_id"] for c in d["slate"]]), (1, ["1"]))
        bad["sport"] = "nba"; d = {"slate": [good, bad], "meta": {}}
        self.assertEqual(publication_qc.drop_bad(d), 0)
        with self.assertRaises(ValueError): publication_qc.validate(d)

    def test_draws_count_in_soccer(self):
        g = lambda h, a: {"sport": "soccer", "result": {"home": h, "away": a}, "last": {"margin": .1, "total": 2.5, "win": .4, "draw": .25, "spread": None, "total_line": None, "market_win": .4, "model3": [.4, .25, .35], "market3": [.4, .3, .3]}}
        r = price_watch.game_metrics([g(2, 0), g(1, 1), g(0, 1)], "last")["winner"]     # we pick home each time, though it is under 50%
        self.assertEqual((r["n"], r["w"], r["l"]), (3, 1, 2))
        self.assertAlmostEqual(r["model_error"], .3392, places=4)
        self.assertAlmostEqual(r["market_error"], .3367, places=4)

    def test_untested_sports_are_recorded_but_are_not_plays(self):
        q = lambda b, over, under: {"book": b, "a": {"line": 2.5, "price": over}, "b": {"line": 2.5, "price": under}}
        m = {"market": "total", "side_labels": {"a": "over", "b": "under"}, "books": [q("A", -110, -110), q("B", -110, -110), q("C", 108, -128)]}
        game = lambda s: {"sport": s, "event_id": "1", "start_utc": AT(15).isoformat(), "away": {"abbr": "A"}, "home": {"abbr": "B"}, "markets": [m]}
        ledger = price_watch.update({"bets": []}, {"slate": [game("nba"), game("soccer")]}, AT(12)); s = price_watch.summary(ledger)
        self.assertEqual([(b["sport"], b.get("why")) for b in ledger["bets"]], [("nba", None), ("soccer", "untested")])
        self.assertEqual((s["open"], [b["sport"] for b in s["latest"]], s["aside"]["by_kind"]["price:soccer"]["open"], len(s["aside"]["latest"])), (1, ["nba"], 1, 1))
        done = {**game("soccer"), "result": {"home_score": 0, "away_score": 1}}
        s = price_watch.summary(price_watch.update(ledger, {"slate": [], "recent": [done]}, AT(18)))
        self.assertEqual((s["aside"]["by_kind"]["price:soccer"]["l"], s["all"]["graded"]), (1, 0))          # a loss is kept, in its own row

    def test_dropped_soccer_flags_come_back_once(self):
        ledger = {"bets": []}
        for _ in range(2):
            price_watch.restore(ledger); price_watch.update(ledger, {"slate": []}, AT(12))
        self.assertEqual((len(ledger["bets"]), {b["why"] for b in ledger["bets"]}), (6, {"untested"}))

    def test_never_both_sides_of_one_prop(self):
        t = lambda side, line, stat="pts": {"player": "P", "stat": stat, "side": side, "line": line}
        saved = {"games": {"nba:1": {"clv_picks": {"P:pts:under": t("under", 7.5)}}}}
        top = {"nba:1": [t("over", 6.5), t("under", 8.5), t("over", 2.5, "reb")], "nba:2": [t("over", 6.5)]}
        props.one_side(top, saved)
        self.assertEqual([[(x["stat"], x["side"]) for x in v] for v in top.values()], [[("pts", "under"), ("reb", "over")], [("pts", "over")]])

    def test_consensus_is_not_a_sportsbook(self):
        P = {"home_win_prob": .5, "draw_prob": .25, "away_win_prob": .25, "total": 2.5, "margin_home": .3, "grid": None}
        ml = lambda b, x: {"book": b, "moneyline": {"away": x, "draw": 250, "home": -120}}
        got = soccer.build_markets([ml("consensus", 400), ml("fanduel", 300)], "A", "B", P)[0]
        self.assertEqual(([b["book"] for b in got["books"]], got["best"][0]["price"]), (["FanDuel"], 300))
        self.assertEqual([b["book"] for b in soccer.build_markets([ml("consensus", 400)], "A", "B", P)[0]["books"]], ["Consensus"])

    def test_tracker_follows_a_renamed_club(self):
        dash = {"slate": [card(AT(14))], "recent": [], "meta": {}}; ledger = {"version": 1, "games": {"soccer:1": {"sport": "soccer", "teams": ["OLD", "BBB"], "start_utc": AT(15).isoformat(), "metrics": {}}}}
        track(copy.deepcopy(dash), ledger, AT(14, 30))
        self.assertEqual(ledger["games"]["soccer:1"]["teams"], ["AAA", "BBB"])


if __name__ == "__main__":
    unittest.main()
