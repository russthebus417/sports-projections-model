"""Soccer ratings: safe fallbacks, club matching, fetching, and cards that add up."""
<<<<<<< HEAD
=======
import contextlib, io
>>>>>>> origin/main
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import soccer
import soccer_xg as X

TODAY = date(2026, 12, 27)
TEAM = lambda i, n: {"team_id": i, "name": n, "short_name": n, "abbr": n[:3].upper(), "gp": 16, "gf": 20, "ga": 20, "points": 22}
UNITED, FOREST, CITY = TEAM("360", "Manchester United"), TEAM("393", "Nottingham Forest"), TEAM("382", "Manchester City")


class Reply:
    def __init__(self, data, code=200): self.status_code, self.data = code, data
    def json(self): return {"data": self.data}


class SoccerXGTest(unittest.TestCase):
    def test_rates_real_clubs_and_steps_aside_when_it_cannot(self):
        r = X.Ratings(X.load(None), TODAY); e = r.expect("EPL", UNITED, FOREST); self.assertGreater(e["home"], e["away"]); self.assertTrue(.1 < e["home_edge"] < .8)
        self.assertNotEqual(r.club("EPL", UNITED), r.club("EPL", CITY)); self.assertIsNone(r.expect("UCL", UNITED, FOREST)); self.assertIsNone(r.expect("EPL", UNITED, TEAM("999999", "Newly Promoted Town"))); self.assertIsNone(r.expect("EPL", UNITED, UNITED))
        self.assertIsNone(X.Ratings(X.load(None), date(2027, 8, 20)).expect("EPL", UNITED, FOREST))      # a new season starts from the old model until there are games

    def test_no_peeking_at_today(self):
        s = X.load(None); a = X.Ratings(s, TODAY).expect("EPL", UNITED, FOREST); i, j = s["clubs"]["360"], s["clubs"]["393"]; s["leagues"]["EPL"]["matches"]["new"] = ["2026-12-27", i, j, 0, 9, 0., 5.]
        self.assertEqual(a, X.Ratings(s, TODAY).expect("EPL", UNITED, FOREST)); self.assertLess(X.Ratings(s, TODAY + timedelta(days=1)).expect("EPL", UNITED, FOREST)["home"], a["home"])

    def test_similar_names_are_not_guessed(self):
        self.assertIsNone(X.same_club(["Manchester"], {"a": "Manchester United", "b": "Manchester City"})); self.assertEqual(X.same_club(["AJ Auxerre"], {"a": "Auxerre", "b": "Angers"}), "a"); self.assertIsNone(X.same_club(["Real Madrid"], {"a": "Atletico Madrid", "b": "Real Sociedad"}))

    def test_card_adds_up_and_falls_back(self):
        now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc); m = {"league": "eng.1", "event_id": "1", "away": FOREST, "home": UNITED, "start": now + timedelta(hours=5), "status": "Scheduled", "result": None, "venue": "", "broadcast": "", "completed": False, "state": "pre"}
        c = soccer.build_card(m, [], now, X.Ratings(X.load(None), TODAY)); self.assertEqual(c["model_version"], X.VERSION); self.assertAlmostEqual(sum(v for _, v in c["how"]["pieces"]), c["proj"]["margin_home"], 2); self.assertAlmostEqual(sum(c["proj"][k] for k in ("home_win_prob", "draw_prob", "away_win_prob")), 1)
        old = soccer.build_card(m, [], now); self.assertEqual(old["model_version"], soccer.MODEL_VERSION)
        for x in (c, old): t = x["how"]["total"]; self.assertAlmostEqual(t["start"] + sum(v for _, v in t["pieces"]), x["proj"]["total"], 2); self.assertAlmostEqual(sum(v for _, v in x["how"]["pieces"]), x["proj"]["margin_home"], 2); self.assertLess(abs(dict(t["pieces"]).get("other", 0)), .1)

    def test_reasons_are_split_and_add_up(self):
        r = X.Ratings(X.load(None), TODAY); e = r.expect("EPL", UNITED, FOREST); z = r.reasons("EPL", UNITED, FOREST); w = dict(z["margin"]); self.assertEqual(set(w), {f"{k}_{s}" for k in ("attack", "defense", "finishing", "saves") for s in ("home", "away")} | {"home", "other"}); self.assertAlmostEqual(sum(w.values()), e["home"] - e["away"], 6); self.assertAlmostEqual(z["start"] + sum(v for _, v in z["total"]), e["home"] + e["away"], 6)
        self.assertGreater(w["home"], 0); self.assertLess(abs(w["other"]), .01); f, ix, _ = r._league("EPL"); i = ix[r.club("EPL", UNITED)]; self.assertGreater(w["attack_home"] * f.chances.attack[i], 0)      # a better attack than average helps its own side
        now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc); m = {"league": "eng.1", "event_id": "1", "away": FOREST, "home": UNITED, "start": now + timedelta(hours=5), "status": "Scheduled", "result": None, "venue": "", "broadcast": "", "completed": False, "state": "pre"}
        c = soccer.build_card(m, [], now, r); self.assertRegex(c["how"]["notes"]["attack_home"]["text"], r"^Makes \d\.\d\d expected goals a match, #\d+ of 20\.$"); print(c["how"])

    def test_refresh_adds_only_new_matches_and_never_keeps_the_key(self):
        s = X.load(None); lg = s["leagues"]["EPL"]; h, a = s["clubs"]["360"], s["clubs"]["393"]; seen = next(iter(lg["matches"])); calls = []
        team = lambda i: {"id": i, "name": lg["names"][i]}; m = {"id": "m_new", "status": "finished", "time_utc": "2026-12-27T15:00:00Z", "home_team": team(h), "away_team": team(a), "score_home": 2, "score_away": 1}
        shots = {"periods": [{"shots": [{"id": str(i), "team_id": h if i % 2 else a, "expected_goals": .25, "minute": i} for i in range(1, 9)]}]}
        class S:
            def get(self, url, headers=None, timeout=None):
                calls.append(url); assert headers["X-API-KEY"] == "hush"
                if url.endswith("/shots"): return Reply(shots)
                return Reply([m, {**m, "id": seen}]) if lg["id"] in url else Reply(None, 500)
<<<<<<< HEAD
        now = datetime(2026, 12, 27, 20, tzinfo=timezone.utc).timestamp(); self.assertEqual(X.refresh(s, "hush", S(), now), 1); self.assertEqual(lg["matches"]["m_new"], ["2026-12-27", h, a, 2, 1, 1., 1.]); self.assertEqual(sum(u.endswith("/shots") for u in calls), 1)
=======
        now = datetime(2026, 12, 27, 20, tzinfo=timezone.utc).timestamp()
        with contextlib.redirect_stdout(io.StringIO()): added = X.refresh(s, "hush", S(), now)      # the other leagues fail on purpose; in the log that looked like a real outage
        self.assertEqual(added, 1); self.assertEqual(lg["matches"]["m_new"], ["2026-12-27", h, a, 2, 1, 1., 1.]); self.assertEqual(sum(u.endswith("/shots") for u in calls), 1)
>>>>>>> origin/main
        self.assertEqual(X.refresh(s, "hush", S(), now + 60), 0)
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.json"; X.save(s, p); text = p.read_text(); self.assertLess(len(text), 2000); self.assertNotIn("hush", text); self.assertIn("m_new", X.load(p)["leagues"]["EPL"]["matches"])
            p.write_text("{broken"); self.assertNotIn("m_new", X.load(p)["leagues"]["EPL"]["matches"])


if __name__ == "__main__":
    unittest.main()
