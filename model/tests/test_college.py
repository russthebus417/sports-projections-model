"""College games: ratings use only earlier games, cards match the shape the app expects, and results and bad feeds are handled."""
from __future__ import annotations
import copy, json, tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import college as C
import price_watch
from data.types import MarketLine
from models import college_rating as R

NOW = datetime(2026, 12, 26, 17, 0, tzinfo=timezone.utc); TODAY = date(2026, 12, 26); IDS = [str(i) for i in range(101, 121)]


def season(seed=1, n=400):
    rng = np.random.default_rng(seed); true = {t: 20 - 2 * i for i, t in enumerate(IDS)}; rows = []
    for i in range(n):
        h, a = rng.choice(IDS, 2, replace=False); m = true[h] - true[a] + 2.3 + rng.normal(0, 6); t = 52 + rng.normal(0, 8)
        hs = max(0, round((t + m) / 2)); as_ = max(0, round((t - m) / 2)); hs += hs == as_
        rows.append(dict(gid=str(i), season=2026, start=pd.Timestamp("2026-09-01", tz="UTC"), h=h, a=a, hn="T" + h, an="T" + a, hab="A" + h, aab="A" + a, hs=hs, as_=as_, neutral=False, day=str(date(2026, 9, 1) + timedelta(days=i // 5))))
    return pd.DataFrame(rows), true


def test_rating():
    g, true = season(); r = R.CollegeRating("ncaaf", g, "2026-12-26")
    order = sorted(IDS, key=lambda t: -r.m[t]); assert np.corrcoef([true[t] for t in order], range(20))[0, 1] < -.97
    assert 1.5 < r.predict("101", "102")[0] < 8 and abs(r.predict("101", "102", True)[0] - r.predict("101", "102")[0] + 2.3) < 1e-9
    early = R.CollegeRating("ncaaf", g, "2026-10-01"); changed = g.copy(); changed.loc[changed.day >= "2026-10-01", "hs"] = 99
    assert early.state() == R.CollegeRating("ncaaf", changed, "2026-10-01").state()      # later games can't leak in
    assert r.predict("101", "999999")[0] == r.predict("101", "0")[0]                      # unknown team uses the shared rating
    s = R.load_state(); assert set(s) == {"ncaaf", "ncaab"} and len(s["ncaab"]["m"]) > 300 and len(s["ncaaf"]["m"]) > 120
    assert R.season_for("ncaaf", date(2027, 1, 5)) == 2026 and R.season_for("ncaab", date(2026, 12, 1)) == 2027
    return r, g


def event(i, h, a, start, state="STATUS_SCHEDULED", hs=None, as_=None, done=False):
    t = lambda s, x, sc: {"homeAway": s, "score": str(sc) if sc is not None else "0", "curatedRank": {"current": 3 if x == "101" else 99}, "records": [{"summary": "9-3"}],
                          "team": {"id": x, "abbreviation": "A" + x, "displayName": f"School {x} Bears", "shortDisplayName": f"School {x}", "color": "112233", "alternateColor": "ffffff"}}
    return {"id": str(i), "date": start.strftime("%Y-%m-%dT%H:%MZ"), "competitions": [{"neutralSite": True, "notes": [{"headline": "Test Bowl"}], "competitors": [t("home", h, hs), t("away", a, as_)],
            "status": {"type": {"name": state, "completed": done, "shortDetail": "Final/OT" if done else ""}}}]}


def quote(book, sp=-4.5, tot=52.0, ml=(-190, 160)):
    return MarketLine(book=book, spread_home=sp, spread_home_price=-110, spread_away_price=-110, total=tot, over_price=-108, under_price=-112, ml_home=ml[0], ml_away=ml[1],
                      open_spread_home=-3.0, open_total=50.5, captured_utc=NOW.isoformat())


def test_cards():
    r, g = test_rating(); soon = NOW + timedelta(hours=3)
    games = C.parse_scoreboard({"events": [event(1, "101", "104", soon), event(2, "105", "106", soon), event(3, "-1", "-2", soon), {"id": "bad"}]})
    assert [x["id"] for x in games] == ["1", "2"] and games[0]["home"]["rank"] == 3 and games[0]["away"]["rank"] is None
    books = [quote("draftkings"), quote("fanduel"), quote("betmgm", -5.0)]
    ev = [{"id": 77, "home_team": "School 101 Bears", "away_team": "School 104 Bears", "commence_time": soon, "lines": books},
          {"id": 78, "home_team": "School 106 Bears", "away_team": "School 105 Bears", "commence_time": soon, "lines": books}]
    s = C.update("ncaaf", {}, games, ev, r, TODAY, NOW); a, b = s["cards"]
    assert a["odds_id"] == 77 and b["odds_id"] is None
    assert C.match(games[0], [{**ev[0], "away_team": "Unrelated opponent"}]) == ([],None)
    by = {m["market"]: m for m in a["markets"]}
    assert by["spread"]["consensus"]["line"] == -4.5 and by["spread"]["consensus"]["n_books"] == 3 and a["movement"]["total_open"] == 50.5
    assert abs(by["spread"]["model"]["prob_a"] + by["spread"]["model"]["prob_b"] - 1) < 1e-3
    flipped = {m["market"]: m for m in b["markets"]}; assert flipped["spread"]["consensus"]["line"] == 4.5 and flipped["moneyline"]["consensus"]["fair_prob_b"] < .5
    assert (by["spread"]["model"]["prob_b"] > .5) == (a["proj"]["margin_home"] > 4.5) and (by["total"]["model"]["prob_a"] > .5) == (a["proj"]["total"] > 52)
    assert json.dumps(s, allow_nan=False)
    # basketball: only games with lines
    assert [c["event_id"] for c in C.update("ncaab", {}, games, ev[:1], r, TODAY, NOW)["cards"]] == ["1"]
    # prices vanish for one update: the last card stays
    again = C.update("ncaaf", s, games, [], r, TODAY, NOW + timedelta(minutes=5))["cards"][0]; assert again["snapshot_captured_at"] == a["snapshot_captured_at"] and again["markets"] == a["markets"]
    # started: numbers frozen, then graded
    later = NOW + timedelta(hours=7); live = C.parse_scoreboard({"events": [event(1, "101", "104", soon, "STATUS_IN_PROGRESS", 7, 0), event(2, "105", "106", soon, "STATUS_FINAL", 20, 23, True)]})
    t = C.update("ncaaf", s, live, [], r, TODAY, later); assert t["cards"][0]["proj"] == a["proj"] and t["cards"][0]["result"] is None and t["cards"][1]["result"] == {"home_score": 20, "away_score": 23, "end_type": "OT"}
    # a game we never saw before it started is left out
    assert C.update("ncaaf", {}, live, [], r, TODAY, later)["cards"] == []
    # next day: moves to recent, and drops off after the window
    n = C.update("ncaaf", t, [], [], r, TODAY + timedelta(days=1), later + timedelta(days=1)); assert not n["cards"] and len(n["recent"]) == 2 and set(n["recent"][0]["markets"][0]) == {"market", "side_labels", "consensus"}
    assert len(C.update("ncaaf", n, [], [], r, TODAY + timedelta(days=5), later + timedelta(days=5))["recent"]) == 1 and not C.update("ncaaf", n, [], [], r, TODAY + timedelta(days=12), later + timedelta(days=12))["recent"]
    # dashboard: replaces only college rows, and never makes a play
    dash = {"meta": {"sports": ["nba"]}, "slate": [{"sport": "nba", "event_id": "9", "start_utc": soon.isoformat()}, {"sport": "ncaaf", "event_id": "old", "start_utc": ""}], "recent": [], "upcoming": []}
    C.merge(dash, {"ncaaf": s}, [], TODAY.isoformat()); assert [x["event_id"] for x in dash["slate"]] == ["9", "1", "2"] and dash["meta"]["sports"] == ["nba", "ncaaf", "ncaab"]
    odd = copy.deepcopy(a); odd["markets"][0]["books"][0]["a"]["price"] = 175; assert price_watch.find({**odd, "sport": "nba"}) and not price_watch.find(odd)
    led = {"bets": []}; price_watch.update_games(led, {"slate": [a], "recent": []}, NOW); price_watch.update_games(led, {"slate": [], "recent": [{**C.trim(a), "result": {"home_score": 30, "away_score": 20}}]}, later)
    assert price_watch.game_metrics(list(led["games"].values()), "last")["graded"] == 1
    return r, g, t


def test_teams():
    r, g, t = test_cards(); info = {i: {"abbr": "A" + i, "name": f"School {i} Bears", "short": f"School {i}", "colors": ["112233"]} for i in IDS}
    teams, page = C.team_tables("ncaaf", 2026, g, r, info, C.saved_lines(t["cards"]), {}); assert len(teams) == 20 and teams[0]["place"] == 1 and teams[0]["rating"] > teams[-1]["rating"]
    x = teams[0]; log = page["teams"][x["abbr"]]["games"]; assert x["played"] == len(log) and x["record"] == C.wl([(q[3], q[4]) for q in log]) and all(len(q) == 8 for q in log)
    lines = C.saved_lines(t["cards"]); assert lines[("A104", "2026-12-26", 0)][0] == 4.5 and lines[("A101", "2026-12-26", 1)][0] == -4.5


def test_outs():
    real = C.outs(); raw = json.loads(C.OUTS.read_text())["games"]
    assert {k: len(v) for k, v in real.items()} == {k: len(v["players"]) for k, v in raw.items()}      # every entry in the live file is complete and has two sources
    assert all(x["status"] in ("Out", "Doubtful", "Questionable", "In portal") for v in real.values() for x in v)
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "o.json"; x = {"team": "A101", "player": "Al Q", "position": "QB", "status": "Out", "detail": "Knee", "starting_qb": True, "sources": ["a", "b"]}
        f.write_text(json.dumps({"games": {"1": {"checked_at": "2026-12-26T12:00:00+00:00", "players": [x, {**x, "sources": ["a", "a"]}]}, "2": {"checked_at": "z", "players": []}}})); got = C.outs(f); assert len(got["1"]) == 1 and got["2"] == []
        f.write_text("{"); assert C.outs(f) == {} and C.outs(Path(d) / "none") == {}
    r, _ = test_rating(); soon = NOW + timedelta(hours=3); games = C.parse_scoreboard({"events": [event(1, "101", "104", soon), event(2, "105", "106", soon)]})
    a, b = C.update("ncaaf", {}, games, [], r, TODAY, NOW, got)["cards"]; assert a["injury_report"][0]["player"] == "Al Q" and "Roster adjustment included" in a["drivers"][2] and b["injury_report"] == []
    audit=a["availability_adjustment"]; assert audit["margin_delta"] == -3 and audit["total_delta"] == -3 and not audit["validated"]
    assert a["proj"]["home_score"] == round(audit["baseline"]["home_score"]-3,2)
    assert C.update("ncaaf", {"date":TODAY.isoformat(),"cards":[a]}, games[:1], [], r, TODAY, NOW, {"1":[]})["cards"][0]["availability_adjustment"]["margin_delta"] == 0


if __name__ == "__main__":
    test_teams(); test_outs(); print("college tests passed")

