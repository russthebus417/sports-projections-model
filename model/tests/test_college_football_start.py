"""College football's opening ratings and season rollover (college_football_start.py). No network."""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import college_football_start as F
from models import college_rating as R

NOW = datetime(2027, 8, 20, 12, tzinfo=timezone.utc)


def test_features():
    last = {"1": ["A", 300, 2400, 100], "2": ["A", 0, 0, 900], "3": ["B", 0, 0, 1000], "4": ["B", 100, 500, 0]}; tot = F.totals(last); assert tot["A"] == [300, 2400, 1000]
    ends = {"2024": {"A": 4., "B": 0.}, "2025": {"A": 6., "B": 0.}, "2026": {"A": 10., "B": 0.}}
    f = F.features("A", ["1", "3", "9"], last, tot, ends, 2027)       # his quarterback back, one receiver gone, B's best player in
    assert f["ret_att"] == 1 and f["ret_sk"] == .1 and f["new_sk"] == 1 and f["qbp"] == 0 and f["last"] == 10 and f["talent"] == -5
    assert F.features("A", ["2"], last, tot, ends, 2027)["qbp"] < 0 and F.features("new", ["2"], last, tot, ends, 2027) is None
    assert "10% of last year's rushing" in F.said("A", f) and "100% of its throws" in F.said("A", f) and "transfers" in F.said("A", f)


def test_starts():
    base = {"last": 0., "ret_sk": .4, "ret_att": .5, "new_sk": .1, "qbp": 0., "talent": 0.}; feats = {str(i): dict(base) for i in range(1, 121)}; feats["1"]["ret_sk"] = .9
    prior = {"m": {**{str(i): 0. for i in range(1, 131)}, "0": -20.}}; s = F.starts(feats, prior)
    assert s["1"] - s["2"] > 3 and abs(sum(s.values())) < 1e-6 and "0" not in s
    assert F.starts({k: {**v, "ret_sk": .9} for k, v in feats.items()}, prior) is None       # ESPN still lists last year's rosters
    assert F.starts(dict(list(feats.items())[:50]), prior) is None


def test_refresh():
    saved = {"season": 2027, "ends": {"2026": {"A": 1., "B": 2., "0": -9.}}, "players": {str(i): ["A", 0, 0, 900] for i in range(3)} | {"9": ["B", 40, 200, 900]}, "teams": {}}; asked = []
    def fetch(t): asked.append(t); return [str(i) for i in range(80)] if t == "A" else ["9"]
    s = F.refresh(saved, set(), NOW, fetch); assert sorted(asked) == ["A", "B"] and set(s["teams"]) == {"A"}       # a thin roster isn't used
    asked.clear(); F.refresh(s, set(), NOW + timedelta(minutes=30), fetch); assert not asked
    F.refresh(s, set(), NOW + timedelta(days=1), fetch); assert sorted(asked) == ["A", "B"]
    asked.clear(); F.refresh(s, {"A"}, NOW + timedelta(days=1), fetch); assert asked == ["B"]       # A has played, so its roster is settled


def test_seasons():
    st = R.load_state(); path = Path(tempfile.mkdtemp()) / "s.json"
    assert F.current(2026, st, path, set(), NOW) == (st, None, {}) and not path.exists()       # nothing changes this season
    ends = json.loads(F.ENDS.read_text()); assert len(ends) >= 3 and all(len(v) > 120 for v in ends.values())
    p, q, e = F.roll(st["ncaaf"], st["ncaaf_box"], st["ncaaf"]["season"]); y = str(p["season"]); assert p is st["ncaaf"] and list(e) == [y]
    assert max(abs(e[y][t] - v) for t, v in ends.get(y, e[y]).items() if t in e[y]) < 2.
    empty = pd.DataFrame({c: pd.Series(dtype=object) for c in ("status", "game_date", "game_id", "season", "home_id", "away_id", "home_team", "away_team", "home_abbreviation", "away_abbreviation", "home_score", "away_score", "neutral_site")})
    g = R.tidy("ncaaf", empty); start = {t: v + 1 for t, v in st["ncaaf"]["m"].items() if t != "0"}; t = next(iter(start))
    r = R.add_box(R.CollegeRating("ncaaf", g, "2027-08-20", st["ncaaf"], start), g, None, "2027-08-20", st["ncaaf_box"], start); assert abs(r.m[t] - start[t]) < 1e-6 and r.mu > 40      # before the first game


if __name__ == "__main__":
    test_features(); test_starts(); test_refresh(); test_seasons(); print("college football start tests passed")
