"""The source test: right matches, right counts, polite calls, and nothing private kept."""
import json
from datetime import datetime, timedelta, timezone

import source_test as S

NOW = datetime(2026, 12, 30, 18, tzinfo=timezone.utc); START = "2026-12-31T00:00:00+00:00"
team = lambda a, n, **k: {"abbr": a, "name": n, **k}
book = lambda b, a, h: {"book": b, "a": a, "b": h, "stale": False}
CARD = {"sport": "nba", "event_id": "1", "start_utc": START, "away": team("NO", "New Orleans Pelicans"), "home": team("DET", "Detroit Pistons"), "result": None,
        "injury_report": [{"player": "Al Out", "status": "Out"}, {"player": "Bo Hurt Jr.", "status": "Questionable"}, {"player": "Cy Gone", "status": "Out"}],
        "markets": [{"market": "spread", "consensus": {"line": -9.5}, "books": [book("DraftKings", {"line": 9.5, "price": -110}, {"line": -9.5, "price": -110}), book("FanDuel", {"line": 9, "price": -110}, {"line": -9, "price": -110})]},
                    {"market": "total", "consensus": {"line": 220.5}, "books": [book("DraftKings", {"line": 220.5, "price": -110}, {"line": 220.5, "price": -110})]}]}
row = lambda **k: {"event_id": "e", "league": "nba", "sportsbook": "draftkings", "home_team": "DET Pistons", "away_team": "NO Pelicans", "event_start_time": "2026-12-31T00:10:00Z", "is_live": False, **k}
LINES = [row(market_type="point_spread", selection_type="away", line=9.5, odds_american=-112), row(market_type="point_spread", selection_type="home", line=-9.5, odds_american=-108),
         row(market_type="total_points", selection_type="over", line=222.5, odds_american=-110), row(market_type="total_points", selection_type="under", line=222.5, odds_american=-110)]
prop = lambda b, side, line, price: row(sportsbook=b, market_type="player_points", player_name="Dániss Jenkins", selection_type=side, line=line, odds_american=price)
PROPS = [prop("draftkings", "over", 14.5, -108), prop("draftkings", "under", 14.5, -118), prop("draftkings", "over", 19.5, 300), prop("draftkings", "under", 19.5, -450), prop("fanduel", "over", 15.5, -110), prop("fanduel", "under", 15.5, -118)]
MINE = {"games": {"nba:1": {"Daniss Jenkins": {"team": "DET", "minutes": 30, "sit": 0, "stats": {"pts": {"line": 14.5, "p_over": .49, "n": 3, "proj": 16., "own": 16., "l10": [15] * 10, "books": [{"book": b, "line": 14.5, "over": -108, "under": -118} for b in ("DraftKings", "FanDuel", "BetMGM")]}}}}}}


class Reply:
    def __init__(self, code, j=None): self.status_code, self.j = code, j
    def json(self): return self.j


def test_matching():
    assert S.pair_games([CARD], LINES) == {"e": "nba:1"}
    late = {**CARD, "event_id": "2", "start_utc": "2026-12-31T05:00:00+00:00"}; assert S.pair_games([late], LINES) == {}
    assert S.pair_games([CARD, {**CARD, "event_id": "9"}], LINES) == {}, "two equally good games: no guess"


def test_lines():
    c = S.compare_lines([CARD], S.their_lines(LINES, {"e": "nba:1"}))
    assert (c["matched"], c["spread_same_book"], c["spread_same_line"], c["spread_price_close"], c["spread_avg_gap"]) == (1, 1, 1, 1, 0)
    assert (c["total_same_book"], c["total_same_line"], c["total_avg_off_1"]) == (1, 0, 1)


def test_props():
    c = S.compare_props("nba", MINE["games"], S.their_props(PROPS, {"e": "nba:1"}))
    assert (c["pts_ours"], c["pts_theirs"], c["pts_theirs_both"], c["pts_same_book"], c["pts_same_line"], c["pts_price_close"]) == (1, 1, 1, 2, 1, 1), c
    assert S.their_props([{**PROPS[0], "league": "nhl"}], {"e": "nhl:1"})["nhl:1"]["daniss jenkins"].keys() == {"hpts"}


def test_injuries():
    r = {"data": [{"players": [{"name": "Al Out", "status": "OUT"}, {"name": "Bo Hurt", "status": "Questionable"}]}]}; c = S.compare_injuries([CARD], r)
    assert (c["our_out"], c["their_out_too"], c["they_miss"], c["their_maybe_listed"]) == (2, 1, 1, 1)


def test_run_is_polite_and_keeps_only_counts():
    waits, seen = [], []
    def web(url, params, headers, timeout):
        seen.append((url, params)); assert "SECRET" not in url + str(params)
        if "playbook" in url: return Reply(200, {"data": []}) if "injuries" in url else Reply(403, {"error": "SECRET"})
        if params["market"] == "props" and "cursor" not in params: return Reply(200, {"data": PROPS[:3], "pagination": {"has_more": True, "next_cursor": "c"}})
        return Reply(200, {"data": PROPS[3:] if params["market"] == "props" else LINES, "pagination": {"has_more": False}})
    mk = lambda b, g: S.Source(b, "SECRET", g, web, waits.append); state = S.run({"slate": [CARD]}, MINE, {}, NOW, mk(S.SHARP, 5.5), mk(S.PLAY, 1)); look = state["looks"][0]
    assert look["sharp"]["nba"]["props"]["rows"] == 6 and look["sharp"]["nba"]["props"]["complete"] and look["splits"]["answer"] == 403 and state["playbook_left"] == 494
    assert waits.count(5.5) == look["sharp_calls"] - 1; text = json.dumps(state)
    for private in ("SECRET", "Jenkins", "Al Out", "Pistons", "-118"): assert private not in text, private
    again = S.run({"slate": [CARD]}, MINE, state, NOW + timedelta(hours=2), None, mk(S.PLAY, 1)); assert "splits" not in again["looks"][1], "splits once a day"
    state["playbook_left"] = 100; assert S.run({"slate": [CARD]}, MINE, state, NOW, None, mk(S.PLAY, 1))["looks"][-1]["playbook"] == {}, "stops before the free units run out"


def test_slow_down():
    waits = []; api = S.Source("b", "k", 0, lambda *a, **k: Reply(429), waits.append); assert api.get("/x") is None and api.trouble == {"429": 2} and 61 in waits


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f()
    print("ok")
