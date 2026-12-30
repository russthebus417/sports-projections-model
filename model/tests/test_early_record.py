"""First lines and set-time snapshots (early_record.py). No network."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import early_record as E

T0 = datetime(2026, 12, 30, 12, tzinfo=timezone.utc); START = T0 + timedelta(hours=30)


def card(total=None, ours=230., spread=None, margin=0., eid="1", sport="nba", start=START, **k):
    books = [{"book": b, "a": {"line": total, "price": p}, "b": {"line": total, "price": -115}} for b, p in (("X", -112), ("Y", -105))] if total else []
    return {"sport": sport, "event_id": eid, "start_utc": start.isoformat(), "away": {"abbr": "AWY"}, "home": {"abbr": "HOM"}, "proj": {"total": ours, "margin_home": margin}, "movement": {"total_open": total},
            "markets": [{"market": "total", "consensus": {"line": total}, "books": books}, {"market": "spread", "consensus": {"line": spread}, "books": []}], **k}


def test_fresh_first_line():
    s = E.update({}, {"slate": []}, [{"games": [card(), card(220., eid="2")]}], T0); assert s["games"]["nba:1"]["first"] == {} and not s["games"]["nba:2"]["first"]["total"]["fresh"]      # already up when we first looked
    s = E.update(s, {"slate": []}, [{"games": [card(222.)]}], T0 + timedelta(minutes=30)); f = s["games"]["nba:1"]["first"]["total"]; assert f["fresh"] and (f["line"], f["ours"], f["price"], f["book"]) == (222., 230., -105, "Y")
    s = E.update(s, {"slate": []}, [{"games": [card(222.5)]}], T0 + timedelta(hours=1)); assert s["games"]["nba:1"]["first"]["total"]["line"] == 222. and [w["game"] for w in s["watch"] if w["fresh"]] == ["nba:1"]
    s = E.update(s, {"slate": []}, [{"games": [card(226.)]}], T0 + timedelta(hours=2)); assert "nba:1" not in [w["game"] for w in s["watch"]]      # it moved
    late = E.update(E.update({}, {"slate": [card()]}, [], T0), {"slate": [card(222.)]}, [], T0 + timedelta(hours=9)); assert not late["games"]["nba:1"]["first"]["total"]["fresh"]      # too long since the last look


def test_snapshots_and_record():
    s = E.update({}, {"slate": [card()]}, [], T0)
    for h in (1, 10, 25, 28.5, 29.2): s = E.update(s, {"slate": [card(222. + h / 10)]}, [], T0 + timedelta(hours=h)); s["updated_at"] = (T0 + timedelta(hours=h)).isoformat()
    g = s["games"]["nba:1"]; assert set(g["at"]) == {"24", "6", "2", "1"} and g["at"]["24"]["left"] == 20
    s = E.update(s, {"slate": [card(260.)]}, [], START + timedelta(minutes=5)); assert s["games"]["nba:1"]["last"]["total"][0] < 225.1      # nothing is saved after the start
    s = E.update(s, {"recent": [card(225., result={"home_score": 120, "away_score": 110})]}, [], START + timedelta(hours=3)); r = s["record"]; assert r["nba:total"]["w"] == 1 and r["nba:total:fresh"]["toward"] == 1 and abs(r["nba:total"]["units"] - 100 / 105) < .001


def test_a_line_that_already_moved_is_not_early():
    c = card(222.); c["movement"]["total_open"] = 215.; assert E.update({}, {"slate": [c]}, [], T0)["watch"] == []


def test_sides():
    x = E.look(card(spread=-3., margin=7.), "spread"); assert x["line"] == 3. and x["ours"] == 7.
    s = E.update({}, {"slate": [card(spread=6.5, margin=-1., sport="ncaaf")]}, [], T0); w = s["watch"][0]; assert w["side"] == "HOM" and w["now"] == -6.5 and w["gap"] == 5.5
    assert E.update({}, {"slate": [card(spread=-1.5, margin=1., sport="nhl")]}, [], T0)["games"]["nhl:1"]["first"] == {}


if __name__ == "__main__":
    test_fresh_first_line(); test_snapshots_and_record(); test_a_line_that_already_moved_is_not_early(); test_sides(); print("early record tests passed")
