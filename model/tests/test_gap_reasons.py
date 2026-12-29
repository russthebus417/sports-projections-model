"""python -m tests.test_gap_reasons"""
import json, os, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import gap_reasons as G, how, past_lines
from models.base import Projection

NOW = datetime(2026, 12, 29, 20, tzinfo=timezone.utc)
def game(sport="nba", ours=-6.5, line=3.5, total=220., tline=221., **k):
    return {"sport": sport, "event_id": "1", "start_utc": "2026-12-30T00:00:00+00:00", "home": {"abbr": "MEM", "name": "Memphis", "short": "Memphis"}, "away": {"abbr": "SA", "name": "San Antonio", "short": "San Antonio"}, "proj": {"margin_home": ours, "total": total},
            "markets": [{"market": "spread", "consensus": {"line": line}}, {"market": "total", "consensus": {"line": tline, "fair_prob_a": .5}, "model": {"prob_a": .5}}], "how": how.finish([("home", 2.), ("talent_away", -9.)], ours), **k}
def run(g, props=None, results=None): d = {"slate": [g]}; G.explain(d, [], props or {}, results or {}, NOW); return g.get("gap_reasons")
STAR = [{"player": "Big Man", "team": "SA", "status": "Questionable", "plays": {"proj_margin_home": -9.}, "out": {"proj_margin_home": -3.}, "p_out": .4}]

class T(unittest.TestCase):
    def test_small_gaps_say_nothing(self): self.assertIsNone(run(game(ours=-4.)))

    def test_star_who_may_sit(self):
        r = run(game(scenarios=STAR))[0]; self.assertEqual(r["head"], "The books have MEM 3.0 points better than we do."); self.assertEqual((r["reasons"][0]["level"], r["reasons"][0]["kind"]), ("likely", "questionable")); self.assertIn("60% chance to play", r["reasons"][0]["text"]); self.assertIn("him sitting", r["reasons"][0]["text"]); self.assertIn("51%", r["trust"])
        self.assertNotIn("questionable", [x["kind"] for x in run(game(ours=-1., scenarios=STAR, line=6.))[0]["reasons"] if "chance to play" in x["text"] and "sitting" in x["text"]])

    def test_best_guess_when_nothing_fits(self):
        x = run(game())[0]["reasons"]; self.assertEqual([r["level"] for r in x], ["guess"]); self.assertIn("too high on SA's roster", x[0]["text"])
        self.assertIn("assume the books know something", run(game(how=None))[0]["reasons"][0]["text"])

    def test_moves_and_only_real_news(self):
        rep = lambda t, h=3: {"title": t, "url": "https://x.y/z", "publisher": "P", "published_at": (NOW - timedelta(hours=h)).isoformat(), "categories": ["availability"], "teams": ["SA"]}
        g = lambda *t, **k: run(game(movement={"spread_open": 6., "spread_now": 3.5}, news_review={"reports": [rep(x) for x in t]}, **k))[0]["reasons"][0]
        self.assertEqual(g("Spurs star ruled out tonight")["news"]["title"], "Spurs star ruled out tonight")
        for bad in ("Spurs vs Grizzlies Injury Report", "Spurs look to snap skid"): x = g(bad); self.assertNotIn("news", x); self.assertIn("no report", x["text"]); self.assertEqual(x["level"], "guess")
        self.assertNotIn("news", g("Denver Nuggets guard out tonight", sport="ncaab"))

    def test_move_names_who_is_out(self):
        mv = dict(movement={"spread_open": 6., "spread_now": 3.5}); x = run(game(**mv, player_inputs={"teams": {"SA": {"players": [{"player": "Big Man", "status": "Out", "component_points": 2.4}, {"player": "Bench Guy", "status": "Out", "component_points": .1}]}}}))[0]["reasons"][0]
        self.assertEqual(x["level"], "likely"); self.assertIn("who's out: Big Man (SA).", x["text"]); self.assertNotIn("Bench", x["text"])
        clues = ["Trade (SA): trade guide and proposals (ESPN).", "SA G Star Man went from Out to Questionable (1.8 hr before the move)."]; self.assertIn("Star Man went from", run(game(**mv, news_review={"investigation": {"spread": {"timing_clues": clues}}}))[0]["reasons"][0]["text"])

    def test_standing_disagreement(self):
        rows = [["nba", str(i), f"2026-12-{1 + i // 5:02d}", *(("MEM", "SA") if i % 2 else ("X", "Y")), 6. if i % 2 else 0., 0., None] for i in range(100)]
        d = {"slate": [game()]}; G.explain(d, rows, {}, {}, NOW); self.assertIn("standing", [r["kind"] for r in d["slate"][0]["gap_reasons"][0]["reasons"]])

    def test_low_scoring_totals_compare_chances(self):
        g = game("soccer", ours=0., line=0., total=2.9, tline=2.5); self.assertIsNone(run(g)); g["markets"][1]["model"]["prob_a"] = .35; self.assertIn("more goals", run(g)[0]["head"])

    def test_started_games_are_cleared(self): g = game(gap_reasons=[1]); g["start_utc"] = "2026-12-29T19:00:00+00:00"; self.assertIsNone(run(g))

    def props(self, gone=True):
        man = lambda t, l, o: {"team": t, "stats": {"pts": {"line": l, "own": o, "proj": o}}}; rows = {**{f"H{i}": man("MEM", 12.5, 12.) for i in range(6)}, **{f"A{i}": man("SA", 12.5, 12.) for i in range(6)}}
        past = {f"nba:{k}": {"start": f"2026-12-2{k}T00:00:00+00:00", "players": {**{n: {"team": r["team"], "close": {"pts": [12.5, .5]}} for n, r in rows.items()}, **({"Big Man": {"team": "SA", "close": {"pts": [25.5, .5]}}} if gone else {})}} for k in range(4, 8)}
        return {"generated_at": (NOW - timedelta(minutes=20)).isoformat(), "games": {"nba:1": rows}}, {"games": past}

    def test_missing_props_move_the_margin(self):
        p, r = self.props(); x = G.tell(p, r, "nba:1", ("MEM", "SA"), NOW); self.assertEqual(x["SA"]["gone"], [("Big Man", 25.5)]); self.assertAlmostEqual(G.props_shift(x, "MEM", "SA"), .612, 3); self.assertIn("Big Man", G.note(x, .6, "MEM", "SA"))
        p2, r2 = self.props(False); self.assertEqual(G.props_shift(G.tell(p2, r2, "nba:1", ("MEM", "SA"), NOW), "MEM", "SA"), 0.); p2["games"]["nba:1"].pop("H0"); p2["games"]["nba:1"].pop("H1"); self.assertIsNone(G.tell(p2, r2, "nba:1", ("MEM", "SA"), NOW))
        with tempfile.TemporaryDirectory() as t:
            for n, v in (("POSTED_PROPS", p), ("PROP_HISTORY", r)): (Path(t) / n).write_text(json.dumps(v)); os.environ[n] = str(Path(t) / n)
            self.assertAlmostEqual(G.from_files("nba:1", "MEM", "SA", NOW)[0], .612, 3); self.assertEqual(G.from_files("nba:1", "MEM", "SA", NOW + timedelta(hours=4))[0], 0.)
            for n in ("POSTED_PROPS", "PROP_HISTORY"): del os.environ[n]
        self.assertIn("props", [q["kind"] for q in run(game(), p, r)[0]["reasons"]])

    def test_nudge_adds_up(self):
        q = Projection(sport="nba", event_id="1", model_name="x", proj_margin_home=4., proj_total=220., home_win_prob=.62, proj_home_score=112., proj_away_score=108., adjustments={"how_final": how.finish([("home", 4.)], 4.)}); past_lines.nudge("nba", q, -.6, "propstell", "why")
        self.assertEqual(q.proj_margin_home, 3.4); self.assertLess(q.home_win_prob, .62); h = q.adjustments["how_final"]; self.assertAlmostEqual(sum(v for _, v in h["pieces"]), 3.4, 2); self.assertEqual(h["notes"]["propstell"]["text"], "why")

if __name__ == "__main__": unittest.main()
