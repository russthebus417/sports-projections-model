"""Who starts at quarterback in college football (college_starters.py). No network."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import college as C
import college_starters as S

T0 = datetime(2026, 11, 14, 17, tzinfo=timezone.utc)


def feed(*men, live=False, status="scheduled"):
    return {"games": [{"id": 1, "start_time": "2026-11-14T17:00:00.000Z", "status": status}], "players": [{"id": i, "full_name": n} for i, (n, _) in enumerate(men)],
            "markets": {str(b): {"event": {S.TYPE: [{"event_id": 1, "player_id": i, "odds": -110, "value": 200.5, "side": "over", "is_live": live} for i, (_, k) in enumerate(men) if b < k]}} for b in range(4)}}


def person(name, att, yds): return {"name": name, "season_pass_attempts": att, "season_pass_yards": yds, "season_pass_td": 0, "season_pass_int": 0}


PEOPLE = {"10": {"players": {"-1": person("Star Man", 300, 2700), "-2": person("Back Up", 12, 40)}}, "20": {"players": {"-3": person("Other Guy", 250, 1700)}}}
PAST = {"10": [("2026-10-31", {"-1": 1.}), ("2026-11-07", {"-1": .9, "-2": .1})], "20": [("2026-11-07", {"-3": 1.})]}
GAME = {"id": "9", "start": T0, "home": {"id": "10", "abbr": "HOM"}, "away": {"id": "20", "abbr": "AWY"}}


def test_props():
    assert S.posted(feed(("Star Man", 3), ("Other Guy", 2))) == [(T0, "Star Man", 3), (T0, "Other Guy", 2)]
    assert S.posted(feed(("Star Man", 3), live=True)) == [] and S.posted(feed(("Star Man", 3), status="complete")) == []


def test_expected():
    x = S.expected([GAME], PEOPLE, PAST, S.posted(feed(("Back Up", 2), ("Other Guy", 2))), "2026-11-14")
    assert x["10"]["from"] == "props" and x["10"]["name"] == "Back Up" and x["10"]["last"] == "Star Man" and -4 < x["10"]["move"] < -1.5 and x["20"]["move"] == 0
    y = S.expected([GAME], PEOPLE, PAST, [], "2026-11-14"); assert y["10"]["from"] == "last game" and y["10"]["name"] == "Star Man" and 0 <= y["10"]["move"] < .3
    assert "10" not in S.expected([GAME], PEOPLE, PAST, S.posted(feed(("Back Up", 2), ("Star Man", 2))), "2026-11-14")      # two men listed alike
    assert S.expected([GAME], PEOPLE, PAST, [(T0 + timedelta(days=1), "Back Up", 2)], "2026-11-14")["10"]["from"] == "last game"
    assert "expect him to start. Star Man played last game" in S.said(x["10"])


def test_no_double_count():
    x = S.expected([GAME], PEOPLE, PAST, S.posted(feed(("Back Up", 2))), "2026-11-14"); p, n = C.quarterbacks(GAME, None, x); assert dict(p)["qb_home"] == x["10"]["move"] and "qb_home" in n
    out = [{"team": "HOM", "player": "Star Man", "position": "QB", "status": "Out"}]; assert "qb_home" not in dict(C.quarterbacks(GAME, out, x)[0])      # the injury report already prices him


def test_regular_replaced():
    use = {"10": [("Star Man", .95, 0, 0), ("Back Up", .05, 0, 0), ("Run Ner", 0, .3, 0)]}; now = T0 - timedelta(hours=5)
    known = S.expected([GAME], PEOPLE, PAST, S.posted(feed(("Back Up", 2))), "2026-11-14"); rep = {}
    assert S.replaced([GAME], rep, use, known, now) == 1 and (rep["9"][0]["player"], rep["9"][0]["status"], rep["9"][0]["source"]) == ("Star Man", "Out", "Sportsbook passing props")
    assert S.replaced([GAME], rep, use, known, now) == 0 and len(rep["9"]) == 1, "never listed twice"
    assert "qb_home" not in dict(C.quarterbacks(GAME, rep["9"], known)[0]), "priced once, as a missing regular"
    m, t, a = C.absences.apply(GAME, 5., 50., [dict(x) for x in rep["9"]], use); assert m < 5 - 2.4
    q = {"9": [{"team": "HOM", "player": "Star Man", "position": "QB", "status": "Questionable"}]}; assert S.replaced([GAME], q, use, known, now) == 1 and [r["status"] for r in q["9"]] == ["Out"]
    assert S.replaced([{**GAME, "_reported": [("HOM", "starman")]}], {}, use, known, now) == 0, "his conference says he can play"
    assert S.replaced([GAME], {}, use, S.expected([GAME], PEOPLE, PAST, [], "2026-11-14"), now) == 0, "last game's passer is no news"
    assert S.replaced([GAME], {}, use, S.expected([GAME], PEOPLE, PAST, S.posted(feed(("Star Man", 2))), "2026-11-14"), now) == 0
    assert S.replaced([GAME], {}, use, known, T0) == 0, "not once it has started"


def test_past_games():
    box = pd.DataFrame([dict(game_id=i, team_id=10, athlete_id=a, athlete_name=n, category="passing", **{"completions/passingAttempts": c, "passingYards": 100}) for i in (1, 2) for a, n, c in ((1, "Star Man", "20/30"), (2, "Back Up", "5/10"))])
    b = S.behind(box, {"1": "2026-10-31", "2": "2026-11-14"}, "2026-11-14", {"10"}); assert b == {"10": [("2026-10-31", {"1": .75, "2": .25})]}


if __name__ == "__main__":
    test_props(); test_expected(); test_no_double_count(); test_regular_replaced(); test_past_games(); print("college starter tests passed")
