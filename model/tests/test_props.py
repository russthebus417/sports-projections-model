"""Offline tests for player props: parsing, fair lines, projections and failure handling."""
import contextlib
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import props
from models import nba_props as P

NOW = datetime(2026, 12, 25, 18, tzinfo=timezone.utc)
START = NOW + timedelta(hours=3)
DASH = {"slate": [{"sport": "nba", "event_id": "9", "start_utc": START.isoformat(), "away": {"abbr": "GS"}, "home": {"abbr": "SA"}},
                  {"sport": "nba", "event_id": "8", "start_utc": (NOW - timedelta(hours=1)).isoformat(), "away": {"abbr": "NY"}, "home": {"abbr": "BOS"}}]}


def feed(stat="pts", quotes=((68, 25.5, -110, -110), (69, 25.5, 100, -125), (75, 26.5, -105, -115)), **k):
    t = "core_bet_type_" + props.TYPES["nba"][stat]
    side = lambda b, ln, s, o: {"event_id": 1, "player_id": 7, "side": s, "odds": o, "value": ln, "is_live": False, **k}
    return {"games": [{"id": 1, "start_time": START.isoformat(), "status": "scheduled", "away_team": {"id": 10, "abbr": "GSW"}, "home_team": {"id": 20, "abbr": "SAS"}}],
            "players": [{"id": 7, "full_name": "Star Player", "team_id": 10}],
            "markets": {str(b): {"event": {t: [side(b, ln, "over", o), side(b, ln, "under", u)]}} for b, ln, o, u in quotes}}


class Projector:
    def __init__(self, today): pass
    def game(self, away, home, start, names):
        return {"Star Player": {"minutes": 34.0, "sit": 0.5, **{s: {"proj": 24.4, "avg": 26.0} for s in P.STATS}}}


def quiet(*a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return props.build(*a, **k)


class PropTests(unittest.TestCase):
    def test_board(self):
        out = quiet(DASH, NOW, lambda sp, s, p: feed(s), Projector)
        self.assertEqual(list(out["games"]), ["nba:9"])      # the started game is left out
        row = out["games"]["nba:9"]["Star Player"]
        m = row["stats"]["pts"]
        self.assertEqual((row["team"], m["line"], m["n"], len(m["books"]), m["proj"], row["sit"]), ("GSW", 25.5, 2, 3, 24.4, 0.5))
        self.assertAlmostEqual(m["p_over"], 0.487, 2)

    def test_live_alternate_and_one_sided_prices_are_ignored(self):
        for k in ({"is_live": True}, {"is_alt_market": True}, {"line_status": "suspended"}, {"side": "over"}):
            self.assertEqual(quiet(DASH, NOW, lambda sp, s, p: feed(s, **k), Projector)["games"], {})

    def test_one_leftover_price_is_hidden(self):
        q = lambda n: {"stats": {"pts": {"books": [0] * n}}}
        rows = {"A": q(5), "B": q(4), "Out": q(1)}
        props.drop_leftovers(rows); self.assertEqual(list(rows), ["A", "B"])
        rows = {"A": q(1), "B": q(1)}
        props.drop_leftovers(rows); self.assertEqual(len(rows), 2)       # early in the day, one book may be all there is

    def test_player_listed_out_keeps_prices_without_a_projection(self):
        class Out(Projector):
            def game(self, *a): return {"Star Player": {"sit": 1.0}}
        row = quiet(DASH, NOW, lambda sp, s, p: feed(s), Out)["games"]["nba:9"]["Star Player"]
        self.assertEqual(row["sit"], 1.0); self.assertNotIn("proj", row["stats"]["pts"])

    def test_failures_stay_contained(self):
        def get(sp, s, p):
            if s == "reb": raise RuntimeError("down")
            return feed(s)
        class Broken:
            def __init__(self, today): raise RuntimeError("no logs")
        out = quiet(DASH, NOW, get, Broken)
        row = out["games"]["nba:9"]["Star Player"]
        self.assertEqual(out["missing"], ["nba reb", "nba projections"])
        self.assertIn("pts", row["stats"]); self.assertNotIn("reb", row["stats"]); self.assertNotIn("minutes", row)

    def summary(self, sport, event, final=True):
        head = {"competitions": [{"status": {"type": {"name": "STATUS_FINAL" if final else "STATUS_IN_PROGRESS", "completed": final}}}]}
        a = lambda n, *s, **k: {"athlete": {"displayName": n}, "stats": list(s), **k}
        if sport == "nba":
            groups = [{"labels": ["MIN", "PTS", "3PT", "REB", "AST"], "athletes": [a("Nicolas Claxton Jr.", "30", "11", "1-4", "9", "2"), a("Bench Guy", didNotPlay=True)]}]
        else:
            groups = [{"name": "rushing", "labels": ["CAR", "YDS", "TD"], "athletes": [a("Back One", "9", "-3", "1")]},
                      {"name": "receiving", "labels": ["REC", "YDS", "TD"], "athletes": [a("Wide Out", "4", "61", "1")]},
                      {"name": "kickReturns", "labels": ["NO", "YDS", "TD"], "athletes": [a("Wide Out", "2", "50", "0")]}]
        return {"header": head, "boxscore": {"players": [{"team": {"abbreviation": "GS"}, "statistics": groups}]}}

    def test_box_scores(self):
        box = props.box_score("nba", self.summary("nba", "1"))
        self.assertEqual(box[("GSW", "nicolas claxton")], {"pts": 11, "reb": 9, "ast": 2, "fg3m": 1, "pra": 22})
        self.assertIsNone(box[("GSW", "bench guy")])
        nfl = props.box_score("nfl", self.summary("nfl", "1"))
        self.assertEqual(nfl[("GS", "back one")], {"pass_yds": 0, "pass_tds": 0, "rush_yds": -3, "rec": 0, "rec_yds": 0})
        self.assertEqual(nfl[("GS", "wide out")]["rec_yds"], 61)      # return yards don't count
        self.assertIsNone(props.box_score("nba", self.summary("nba", "1", final=False)))
        self.assertEqual(props.find_player(box, "Nic Claxton", "GSW"), ("GSW", "nicolas claxton"))
        self.assertIsNone(props.find_player(box, "Nic Claxton", "SAS"))
        two = {("BUF", "josh allen"): {}, ("JAX", "josh allen"): {}}
        self.assertEqual(props.find_player(two, "Josh Allen", "BUF"), ("BUF", "josh allen"))
        self.assertIsNone(props.find_player(two, "Josh Allen", None))

    def test_results_file(self):
        row = lambda line: {"team": "GSW", "stats": {"pts": {"line": line, "p_over": 0.5, "proj": 9.8}}}
        board = lambda line: {"games": {"nba:9": {"Nic Claxton": row(line), "Bench Guy": row(2.5), "Nobody": row(1.5)}}}
        def go(saved, b, now, get):
            with contextlib.redirect_stdout(io.StringIO()):
                return props.update_results(saved, b, DASH, now, get)
        never = lambda *a: self.fail("fetched before the game could be over")
        r = go({}, board(10.5), NOW, never)
        r = go(r, board(11.5), NOW + timedelta(hours=1), never)
        self.assertEqual(r["games"]["nba:9"]["players"]["Nic Claxton"]["close"], {"pts": [11.5, 0.5]})
        self.assertEqual(r["games"]["nba:9"]["players"]["Nic Claxton"]["proj"], {"pts": 9.8})
        def down(*a): raise RuntimeError("down")
        late, empty = START + timedelta(hours=3), {"games": {}}
        self.assertIsNone(go(r, empty, late, down)["games"]["nba:9"]["final"])
        self.assertIsNone(go(r, empty, late, lambda s, e: self.summary(s, e, final=False))["games"]["nba:9"]["final"])
        final = go(r, empty, late, self.summary)["games"]["nba:9"]["final"]
        self.assertEqual((final["Nic Claxton"]["pts"], final["Bench Guy"], "Nobody" in final), (11, "dnp", False))
        self.assertEqual(r["accuracy"]["by_sport"]["nba"]["pts"]["n"], 1)
        self.assertAlmostEqual(r["accuracy"]["by_sport"]["nba"]["pts"]["model_abs"], 1.2)
        go(r, empty, late, never)                                      # graded once
        self.assertEqual(go(r, empty, START + timedelta(days=15), never)["games"], {})
        self.assertEqual(r["accuracy"]["by_sport"]["nba"]["pts"]["n"], 1)

    def test_top_props_follow_the_tested_rule(self):
        quote = lambda b, o, u, ln=25.5: {"book": b, "line": ln, "over": o, "under": u}
        fair = [quote("A", 100, -120), quote("B", -110, -110), quote("C", -112, -108)]
        def row(proj=30.0, books=fair, n=10, **k):
            return {"team": "GSW", "minutes": 34, "sit": 0, "stats": {"pts": {"line": 25.5, "p_over": 0.49, "books": books, "proj": proj, "l10": [20] * n}}, **k}
        t = props.top_props({"Up": row()})
        self.assertEqual([(x["player"], x["side"], x["price"], x["book"]) for x in t], [("Up", "over", 100, "A")])
        self.assertEqual(props.top_props({"Down": row(proj=20.0, books=[quote("A", -120, 100), quote("B", -110, -110), quote("C", -108, -112)])})[0]["side"], "under")
        for bad in (row(proj=26.0), row(n=9), row(books=fair[:2]), row(sit=0.5), row(books=[quote(b, -135, -105) for b in "ABC"]),
                    {k: v for k, v in row().items() if k != "minutes"}):
            self.assertEqual(props.top_props({"X": bad}), [], bad)
        self.assertEqual(len(props.top_props({str(i): row(proj=29 + i) for i in range(5)})), 3)

    def test_top_props_are_graded_once_at_the_last_price_shown(self):
        pick = lambda player, side, line, price: {"player": player, "stat": "pts", "side": side, "line": line, "price": price}
        row = {"team": "GSW", "stats": {"pts": {"line": 10.5, "p_over": 0.5}}}
        rows = {"Nic Claxton": row, "Bench Guy": row}
        def go(saved, board, now):
            with contextlib.redirect_stdout(io.StringIO()):
                return props.update_results(saved, board, DASH, now, self.summary)
        r = go({}, {"games": {"nba:9": rows}, "top": {"nba:9": [pick("Bench Guy", "over", 1.5, 100)]}}, NOW)
        r = go(r, {"games": {"nba:9": rows}, "top": {"nba:9": [pick("Nic Claxton", "over", 10.5, 150), pick("Nic Claxton", "under", 11, -110), pick("Bench Guy", "over", 1.5, 100)]}}, NOW)
        for _ in range(2):
            r = go(r, {"games": {}, "top": {}}, START + timedelta(hours=3))
        self.assertEqual([x["status"] for x in r["games"]["nba:9"]["top"]], ["W", "P", "V"])
        self.assertEqual(r["record"]["by_sport"]["nba"]["w"], 1)
        self.assertEqual(r["graded_picks"]["nba:9"]["top"][0]["status"], "W")
        self.assertEqual({k: r["record"][k] for k in ("w", "l", "p", "units")}, {"w": 1, "l": 0, "p": 1, "units": 1.5})

    def test_prop_clv_requires_later_near_start_quote(self):
        g = {"start": START.isoformat(), "final": {"A": {"pts": 10}}}
        row = {"A": {"stats": {"pts": {"line": 9.5, "p_over": .55, "n": 3}}}}
        pick = {"player": "A", "stat": "pts", "side": "over", "line": 9.5, "price": 100}
        props.track_prop_prices(g, row, [pick], NOW)
        saved = {}
        props.grade_prop_prices(saved, g, "nba")
        self.assertNotIn("clv", saved)
        props.track_prop_prices(g, row, [], START-timedelta(minutes=30))
        props.grade_prop_prices(saved, g, "nba")
        self.assertEqual(saved["clv"]["nba"]["positive"], 1)
        self.assertAlmostEqual(saved["clv"]["nba"]["sum"], .1)

    def test_strength_is_saved_once_and_matches_the_app(self):
        import re
        nba = lambda gap: {"ours": .5 + gap, "market": .5, "price": -110}; nhl = lambda ev: {"chance": (1 + ev) / 2, "price": 100, "ours": .5, "market": .5}
        self.assertEqual([props.strength(nba(x)) for x in (.04, .0601, .15, .1601)], [2, 3, 3, 3]); self.assertEqual([props.strength(nhl(x)) for x in (.021, .0251, .0301, .0401, .0601)], [1, 2, 3, 4, 5]); self.assertIsNone(props.strength({"price": 100}))
        app = (Path(props.__file__).parent.parent / "app.js").read_text(); rule = app[app.index("function strength(p)"):app.index("function strengthNote")]
        self.assertEqual(re.findall(r">= ([0-9.]+) \? (\d)", rule), [("0.06", "5"), ("0.04", "4"), ("0.03", "3"), ("0.025", "2"), ("0.06", "3")])
        p = {"player": "A", "stat": "pts", "side": "over", "line": 9.5, "price": -110, "ours": .7, "market": .5}; g = {}
        props.track_prop_prices(g, {}, [p], NOW, "nba:x"); props.track_prop_prices(g, {}, [{**p, "ours": .54}], NOW, "nba:x"); self.assertEqual(g["clv_picks"]["A:pts:over"]["strength"], 3)
        old = json.loads(props.EARLIER.read_text()); key, plays = next(iter(old.items())); name, n = next(iter(plays.items())); g = {"clv_picks": {k: {"player": "q", "stat": "pts", "side": "over", "line": 1, "price": 100} for k in (name, "Z:pts:over")}}
        props.track_prop_prices(g, {}, [], NOW, key); self.assertEqual((g["clv_picks"][name]["strength"], g["clv_picks"]["Z:pts:over"]["strength"]), (n, None))

    def test_every_posted_play_is_graded_at_its_first_price(self):
        g = {"start": START.isoformat(), "final": None}
        row = lambda line, p: {"A": {"stats": {"pts": {"line": line, "p_over": p, "n": 3}}}, "B": {"stats": {"reb": {"line": 5.5, "p_over": .5, "n": 3}}}, "C": {"stats": {"ast": {"line": 2.5, "p_over": .5, "n": 3}}}}
        pick = lambda n, s, line, price, side="over": {"player": n, "stat": s, "side": side, "line": line, "price": price, "book": "X"}
        props.track_prop_prices(g, row(9.5, .5), [pick("A", "pts", 9.5, 100), pick("B", "reb", 5.5, -110, "under"), pick("C", "ast", 2.5, 100)], NOW)
        props.track_prop_prices(g, row(10.5, .5), [pick("A", "pts", 10.5, -105)], START - timedelta(minutes=30))   # B and C are no longer shown
        g["final"] = {"A": {"pts": 10}, "B": {"reb": 9}, "C": "dnp"}
        saved = {}
        props.grade_posted(saved, "nba:1", g, "nba"); props.grade_posted(saved, "nba:1", g, "nba")
        self.assertEqual([(t["player"], t["line"], t["price"], t["status"], t.get("beat")) for t in saved["posted"]["nba:1"]["plays"]],
                         [("A", 9.5, 100, "W", True), ("B", 5.5, -110, "L", False), ("C", 2.5, 100, "V", None)])
        self.assertEqual(saved["posted_record"]["nba"], {"w": 1, "l": 1, "p": 0, "units": 0.0, "beat": 1, "closed": 2})
        more = [{"player": n, "stat": "pts", "side": "over", "line": 9.5, "price": 100, "strength": k, "entry": e, "status": "W", "close": {"at": (START - timedelta(minutes=5)).isoformat(), "line": 9.5, "p": .52}} for n, k, e in (("D", 1, "2026-12-01T01:00:00+00:00"), ("E", 3, "2026-12-01T01:00:00+00:00"), ("F", 2, "2026-12-01T01:00:00+00:00"), ("G", 5, "2026-12-01T00:00:00+00:00"))]
        box = {"posted": {"nba:2": {"start": START.isoformat(), "plays": more}}}; props.tally(box); self.assertEqual({t["player"] for t in more if t["official"]}, {"G", "E", "F"})      # the first three posted
        self.assertEqual((box["official_record"]["nba"]["w"], box["posted_record"]["nba"]["w"], box["posted_record"]["nba"]["beat"]), (3, 4, 4)); self.assertAlmostEqual(box["posted_record"]["nba"]["value"], .16)
        found = {"top": {"nba:3": [pick("H", "pts", 9.5, 100), pick("A", "pts", 9.5, 100)]}}; props.mark_official(found, {"games": {"nba:3": {"clv_picks": {f"{t['player']}:pts:over": t for t in more[1:]}}}}); self.assertEqual([t["official"] for t in found["top"]["nba:3"]], [False, False])

    def test_an_old_price_is_not_called_the_close(self):
        t = {"line": 9.5, "price": 100, "side": "over", "entry": NOW.isoformat(), "close": {"at": (START - timedelta(minutes=90)).isoformat(), "line": 10.5, "p": .5}}
        self.assertIsNone(props.beat_close(t, START))

    def test_nhl_uses_game_logs_and_shots(self):
        head = {"competitions": [{"status": {"type": {"name": "STATUS_FINAL", "completed": True}}}]}
        s = {"header": head, "boxscore": {"players": [{"team": {"abbreviation": "TB"}, "statistics": [
            {"name": "forwards", "labels": ["G", "A", "S", "SOG"], "athletes": [{"athlete": {"displayName": "Anthony Cirelli"}, "stats": ["1", "2", "4", "0"]}]},
            {"name": "goalies", "labels": ["GA", "SA"], "athletes": [{"athlete": {"displayName": "Goalie One"}, "stats": ["1", "20"]}]}]}]}}
        self.assertEqual(props.box_score("nhl", s), {("TBL", "anthony cirelli"): {"sog": 4, "hpts": 3, "hast": 2}})
        logs = {("TBL", "a cirelli"): 1, ("FLA", "a cirelli"): 2}
        self.assertEqual(props.find_player(logs, "Anthony Cirelli", "TBL"), ("TBL", "a cirelli"))

    def test_top_shots_need_a_worthwhile_price(self):
        books = lambda o, u: [{"book": "A", "line": 2.5, "over": o, "under": u}]
        row = lambda proj, o=-110, u=-110: {"team": "TBL", "stats": {"sog": {"line": 2.5, "p_over": 0.5, "proj": proj, "books": books(o, u)}}}
        t = props.top_shots({"Quiet": row(1.6), "Fair": row(2.6)})
        self.assertEqual([(x["player"], x["side"]) for x in t], [("Quiet", "under")])
        self.assertEqual(props.top_shots({"Costly": row(1.6, u=-160)}), [])
        self.assertEqual(len(props.top_shots({str(i): row(1.2) for i in range(5)})), 3)
        self.assertEqual(props.top_shots({"None": {"team": "TBL", "stats": {"hpts": {}}}}), [])

    def test_nhl_board_gets_projections_and_survives_without_them(self):
        dash = {"slate": [{"sport": "nhl", "event_id": "4", "start_utc": START.isoformat(), "away": {"abbr": "TB"}, "home": {"abbr": "FLA"}}]}
        def get(sport, stat, params):
            j = feed("pts", quotes=((68, 2.5, -110, -110), (69, 2.5, -112, -108)))
            j["games"][0].update(away_team={"id": 10, "abbr": "TB"}, home_team={"id": 20, "abbr": "FLA"})
            for m in j["markets"].values():
                m["event"] = {"core_bet_type_" + props.TYPES["nhl"][stat]: m["event"].popitem()[1]}
            return j
        class Model:
            def __init__(self, *a): pass
            def game(self, *a): return {"Star Player": {"sit": 0.0, "proj": {"sog": 1.5}}}
        class Down:
            def __init__(self, *a): raise RuntimeError("no logs")
        logs = lambda *a: {("TBL", "s player"): [{"sog": 1, "hpts": 0, "hast": 0}]}
        out = quiet(dash, NOW, get, None, logs, Model)
        m = out["games"]["nhl:4"]["Star Player"]["stats"]["sog"]
        self.assertEqual((m["proj"], m["l10"], out["top"]["nhl:4"][0]["side"], out["missing"]), (1.5, [1], "under", []))
        out = quiet(dash, NOW, get, None, logs, Down)
        self.assertEqual((out["missing"], out["top"]), (["nhl projections"], {}))
        self.assertEqual(out["games"]["nhl:4"]["Star Player"]["stats"]["sog"]["l10"], [1])

    def test_prob_over_matches_simulation_basics(self):
        self.assertGreater(P.prob_over(28, 0.14, 24.5), 0.5)
        self.assertLess(P.prob_over(20, 0.14, 24.5), 0.4)
        self.assertAlmostEqual(P.prob_over(5, 1e-4, 4.5), 0.5595, 2)     # close to a Poisson

    def test_projection_uses_role_and_absences(self):
        rows = []
        for n in range(12):
            for team, base in (("GSW", 100), ("SAS", 200)):
                for i in range(9):
                    pts = 30 if i == 0 else 12
                    rows.append({"season": 2027, "game_date": f"2026-11-{n + 1:02d}", "game_id": n, "team_abbreviation": team, "player_id": base + i, "player_name": f"P{base + i}",
                                 "min": 34 if i < 5 else 17.5, "pts": pts, "reb": 5, "ast": 4, "fg3m": 2, "season_type": "regular-season"})
        st = P.State()
        for season, day, _, box, _ in P.box_scores(pd.DataFrame(rows)):
            st.add_game(season, day, box)
        def pts(pid, miss): return P.mean(P.COEF["pts"], st.project("GSW", "SAS", [pid], miss, True, False)[pid]["x"]["pts"])
        self.assertTrue(22 < pts(100, {}) < 32, pts(100, {}))
        self.assertGreater(pts(101, {100: 1.0}), pts(101, {}) * 1.05)      # more to do when the star sits
        self.assertAlmostEqual(pts(100, {100: 0.5}), pts(100, {}), 1)      # projected as if he plays


class PastPropLines(unittest.TestCase):
    def test_nba_picks_need_one_line_and_a_second_look(self):
        import props as M
        q = lambda b, l=25.5, o=100, u=-120: {"book": b, "line": l, "over": o, "under": u}; row = lambda books, **k: {"X": {"team": "GSW", "minutes": 34, "sit": 0, "stats": {"pts": {"line": 25.5, "p_over": .49, "books": books, "proj": 29., "l10": [20] * 10, **k}}}}
        same = [q("A", o=105, u=-125), q("B", o=-105, u=-115), q("C", o=-105, u=-115)]; self.assertEqual([t["side"] for t in M.top_props(row(same))], ["over"])
        self.assertEqual(M.top_props(row(same + [q("D", 24.5)])), [])                      # one book sees it differently
        self.assertEqual(M.top_props(row(same, proj=22., own=29.)), [])                    # his past lines say otherwise
        self.assertEqual(M.top_props(row(same, proj=29., own=25.6)), [])                   # the tested rule uses our number alone

    def test_line_splits_are_counted(self):
        import props as M
        saved = {}; g = {"players": {"A": {"close": {"pts": [20.5, .5]}, "lines": {"pts": [19.5, 20.5]}}, "B": {"close": {"pts": [10.5, .45]}, "lines": {"pts": [10.5, 10.5]}}, "C": {"close": {"pts": [5.5, .5]}, "lines": {"pts": [5.5, 6.5]}}}, "final": {"A": {"pts": 15}, "B": {"pts": 11}, "C": "dnp"}}
        M.count_splits(saved, g, "nba"); self.assertEqual(saved["line_splits"]["nba"], {"lower": {"n": 1, "over": 0, "expected": .5}, "same": {"n": 1, "over": 1, "expected": .45}})

    def test_each_game_counts_once_after_it_starts(self):
        from datetime import datetime, timedelta, timezone
        import props as M
        now = datetime(2026, 12, 29, 20, tzinfo=timezone.utc); g = lambda h: {"start": (now + timedelta(hours=h)).isoformat(), "final": None, "players": {"New Man": {"team": "KC", "close": {"rec_yds": [59.5, .5]}, "proj": {"rec_yds": 50.}, "own": {"rec_yds": 39.5}}}}
        saved = {"games": {"nfl:1": g(-3), "nfl:2": g(3), "nba:3": g(-3)}, "past_props": {"nfl": {"season": 2026, "men": {}, "done": []}}}
        x = M.past_lines(saved, now)["nfl"]; self.assertEqual(x["done"], ["nfl:1"]); a = x["men"]["new man"]["rec_yds"]; self.assertAlmostEqual(a[0], .405, 2)      # against our own number, not the moved one
        self.assertEqual(M.past_lines(saved, now)["nfl"]["men"]["new man"]["rec_yds"], a)
        self.assertEqual(M.past_lines({"past_props": {"nfl": {"season": 2025, "men": {"old": {}}, "done": ["x"]}}}, now)["nfl"]["men"], {})
        self.assertGreater(len(M.past_lines({}, now)["nfl"]["men"]), 200)


if __name__ == "__main__":
    unittest.main()

