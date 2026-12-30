"""College football coaches (college_coaches.py). No network."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import college_coaches as K

NOW = datetime(2026, 12, 30, 17, tzinfo=timezone.utc)
HEAD = "season,coach,school,conference,games,wins,losses,clean_attribution\n"
ROWS = HEAD + "2026,Old Boss,Texas State,X,13,9,4,true\n2026,New Guy,Texas State,X,0,0,0,false\n2026,Big Tex,Texas,X,12,9,3,true\n2026,Fired Man,Miami (OH),X,7,4,3,false\n2026,Rest Of Year,Miami (OH),X,5,2,3,false\n2025,Past Man,Texas,X,12,1,1,true\n"


def game(day): return {"start": day, "home": {"name": "Texas State Bobcats"}, "away": {"name": "Texas Longhorns"}}


def test_table():
    assert K.table(ROWS, 2026) == {"Texas State": ["Old Boss", "New Guy"], "Texas": ["Big Tex", None], "Miami (OH)": ["Fired Man", None]}      # an interim since October is already in the results


def test_school():
    names = ["Texas", "Texas State", "Miami", "Miami (OH)", "San José State", "Hawai'i"]
    assert [K.school(x, names) for x in ("Texas State Bobcats", "Texas Longhorns", "Miami (OH) RedHawks", "Miami Hurricanes", "San Jose State Spartans", "Hawai'i Rainbow Warriors", "Texan Things")] == ["Texas State", "Texas", "Miami (OH)", "Miami", "San José State", "Hawai'i", None]


def test_rating():
    seed = {"A": {"2024": [60., 12], "2025": [30., 13], "2026": [500., 13]}, "B": {"2025": [90., 9]}}
    assert abs(K.rating("A", 2026, seed) - .2 * 90 / 55) < 1e-9, "this season never counts"
    assert K.rating("B", 2026, seed) == 0 and K.rating("nobody", 2026, seed) == 0


def test_attach():
    full = ROWS + "".join(f"2026,C{i},School{i},X,12,6,6,true\n" for i in range(120)); get = lambda *a, **k: full.encode()
    state, g, early = {}, game(NOW), game(NOW - timedelta(days=60)); K.attach(state, [g, early], 2026, NOW, get)
    p, n = K.pieces(g); assert dict(p) == {"coach_home": -2.0} and n["coach_home"]["text"] == "New Guy is filling in for Old Boss."
    assert K.pieces(early) == ([], {}), "the charge is for bowls only"
    g["coaches"]["home"]["stand_in"] = None; g["coaches"]["away"]["rating"] = .5; assert K.pieces(g)[0] == [("coach_away", -.5)]
    def bad(*a, **k): raise OSError("down")
    later = {"coaches": dict(state["coaches"])}; K.attach(later, [game(NOW)], 2026, NOW + timedelta(days=2), bad); assert later["coaches"]["schools"]
    K.attach(later, [x := game(NOW)], 2026, NOW + timedelta(days=9), bad); assert x["coaches"] == {} and K.pieces(x) == ([], {})


if __name__ == "__main__":
    test_table(); test_school(); test_rating(); test_attach(); print("college coach tests passed")
