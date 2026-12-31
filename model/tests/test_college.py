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
    s = R.load_state(); assert set(s) == {"ncaaf", "ncaab", "ncaaf_box"} and len(s["ncaaf_box"]["m"]) > 120 and len(s["ncaab"]["m"]) > 300 and len(s["ncaaf"]["m"]) > 120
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
    odd = copy.deepcopy(a); odd["markets"][0]["books"][0]["a"]["price"] = 185; assert price_watch.find({**odd, "sport": "nba"}) and all(b["held"] for b in price_watch.update({"bets": []}, {"slate": [odd]}, NOW)["bets"])
    led = {"bets": []}; price_watch.update_games(led, {"slate": [a], "recent": []}, NOW); price_watch.update_games(led, {"slate": [], "recent": [{**C.trim(a), "result": {"home_score": 30, "away_score": 20}}]}, later)
    assert price_watch.game_metrics(list(led["games"].values()), "last")["graded"] == 1
    return r, g, t


def test_teams():
    r, g, t = test_cards(); info = {i: {"abbr": "A" + i, "name": f"School {i} Bears", "short": f"School {i}", "colors": ["112233"]} for i in IDS}
    teams, page = C.team_tables("ncaaf", 2026, g, r, info, C.saved_lines(t["cards"]), {}); assert len(teams) == 20 and teams[0]["place"] == 1 and teams[0]["rating"] > teams[-1]["rating"]
    x = teams[0]; log = page["teams"][x["abbr"]]["games"]; assert x["played"] == len(log) and x["record"] == C.wl([(q[3], q[4]) for q in log]) and all(len(q) == 8 for q in log)
    lines = C.saved_lines(t["cards"]); assert lines[("A104", "2026-12-26", 0)][0] == 4.5 and lines[("A101", "2026-12-26", 1)][0] == -4.5


PAGES = {"Sports Betting Dime": """<h3>Test Bowl (Dec. 26)</h3><h4 class="x">School 101</h4><ul><li><strong>Al Quinn, QB</strong> (out, hand injury). Coach said so.</li><li><strong>Ed Safe, S</strong> (plans to play).</li>
  <li><strong>Half Suspended, DL</strong> (suspended for first half).</li><li><strong>Only Here, WR</strong> (opted out).</li></ul><h4>School 104</h4><ul><li><strong>Bo Runner Jr., RB</strong> (opted out).</li><li><strong>Cy Port, WR</strong> (transfer portal).</li></ul>""",
 "Sportsbook Review": """<h3>Test Bowl: School 101 vs. School 104</h3><table><tr><td>School 101</td><td>Al Quinn</td><td>QB</td><td>Injury (Questionable &mdash; missed finale)</td></tr><tr><td>School 101</td><td>Boss Man</td><td>OC</td><td>Fired in Nov.</td></tr>
  <tr><td>School 104</td><td>Cy Port</td><td>WR/KR</td><td>Transfer portal</td></tr><tr><td>School 101</td><td>Ed Safe</td><td>S</td><td>Injury (Questionable)</td></tr><tr><td>School 104</td><td>Dee Line</td><td>DT</td><td>Injury (Out &mdash; season-ending)</td></tr></table>""",
 "Covers": """<h3><b><img></b>School 101 opt-outs, injuries &amp; transfers</h3><table><tr><td><small>Al Quinn, QB</small></td><td>Injured</td><td>512</td><td>Hasn't played since Week 12</td></tr></table>
  <h3>School 104 opt-outs, injuries &amp; transfers</h3><table><tr><td>Bo Runner, RB</td><td>Transfer portal</td><td>15</td><td>17 yards</td></tr><tr><td>Dee Line, DT</td><td>Injured</td><td>9</td><td>Out (3 tackles)</td></tr></table>"""}


def test_outs():
    import college_outs as A
    teams = [{"abbr": "A" + i, "name": f"School {i} Bears", "short": f"School {i}"} for i in IDS] + [{"abbr": "UVA", "name": "Virginia Cavaliers", "short": "Virginia"}, {"abbr": "VT", "name": "Virginia Tech Hokies", "short": "Virginia Tech"}, {"abbr": "PITT", "name": "Pittsburgh Panthers", "short": "Pitt"}, {"abbr": "CMU", "name": "Central Michigan Chippewas", "short": "C Michigan"}]
    find = A.team_finder(teams); assert [find(x) for x in ("Virginia", "Virginia Tech", "Pittsburgh", "Pitt", "Central Michigan", "School", "Alamo Bowl (Dec. 29)")] == ["UVA", "VT", "PITT", "PITT", "CMU", None, None]
    pages = {k: {"at": 0, "rows": A.parse(k, v, find)} for k, v in PAGES.items()}; got = A.agree(pages); who = {x["player"]: x for v in got.values() for x in v}
    assert {k: v["status"] for k, v in who.items()} == {"Al Quinn": "Out", "Bo Runner Jr.": "Out", "Dee Line": "Out", "Cy Port": "In portal"}, who      # one source alone, coaches, players who will play and half-game bans are left out
    assert who["Al Quinn"]["detail"] == "Injured" and got["A101"][0]["position"] == "QB"
    sus = lambda n: {str(i): {"rows": [{"team": "A101", "name": "Joe Doe", "pos": "DL", "kind": "out", "why": "Suspended" if i < n else None}]} for i in range(3)}
    assert A.agree(sus(1))["A101"][0]["detail"] == "Reason not given" and A.agree(sus(2))["A101"][0]["detail"] == "Suspended"
    # pages: read rarely, keep the last good copy, then give up
    n = []; bad = lambda u: n.append(u) or ""; full = {k: {"at": 1e6, "rows": [1] * 6} for k in A.SITES}
    assert A.refresh(full, 2026, teams, 1e6 + 60, bad) == full and not n; assert set(A.refresh(full, 2026, teams, 1e6 + 5 * 3600, bad)) == set(full) and len(n) == 3; assert A.refresh(full, 2026, teams, 1e6 + 40 * 3600, bad) == {}
    # More frequent game-day checks honor failed attempts, and evidence identifies the sources.
    n.clear(); near=A.refresh(full,2026,teams,1e6+3601,bad,every=3600)
    assert len(n)==3 and all(x["attempted_at"]==1e6+3601 for x in near.values())
    A.refresh(near,2026,teams,1e6+3700,bad,every=3600); assert len(n)==3
    with_sources=A.agree(pages,2026)
    assert len(with_sources["A101"][0]["source_checks"])>=2 and all(x["url"].startswith("https://") for x in with_sources["A101"][0]["source_checks"])
    # what they're worth
    box = pd.DataFrame([dict(game_id=i, team_id=t, athlete_id=p, athlete_name=nm, **{"completions/passingAttempts": a, "rushingYards": y, "receivingYards": None}) for i in range(1, 6) for t, p, nm, a, y in
                        ((101, 1, "Al Quinn", "20/30", 40), (101, 2, "Zed Back", None, 100), (104, 3, "Bo Runner", None, 50), (104, 4, "Other Guy", "10/20", 0), (104, 5, "Wide Out", None, 50))])
    use = A.usage(box, {str(i): f"2026-09-0{i}" for i in range(1, 6)}); assert dict((u[0], round(u[2], 2)) for u in use["104"]) == {"Bo Runner": .5, "Other Guy": 0, "Wide Out": .5}
    r, _ = test_rating(); soon = NOW + timedelta(hours=3); games = C.parse_scoreboard({"events": [event(1, "101", "104", soon), event(2, "105", "106", soon)]}); plain = C.update("ncaaf", {}, games, [], r, TODAY, NOW)["cards"]
    rows = got["A101"] + got["A104"]; a, b = C.update("ncaaf", {}, games, [], r, TODAY, NOW, {"1": rows, "2": []}, None, use)["cards"]; audit = a["availability_adjustment"]
    assert abs(a["proj"]["margin_home"] - plain[0]["proj"]["margin_home"] - (-A.QB_BOWL + 8 * .5)) < .02 and abs(a["proj"]["total"] - plain[0]["proj"]["total"] - (-2.1 - 7.8 * (.5 - .107))) < .02 and b["proj"] == plain[1]["proj"]
    assert audit["tested"] and abs(audit["margin_delta"] - (4 - A.QB_BOWL)) < .02 and {x["player"]: x["status"] for x in audit["players"]} == {"Al Quinn": "estimated", "Bo Runner Jr.": "estimated", "Dee Line": "no_extra_adjustment", "Cy Port": "no_extra_adjustment"}
    lost = {t: [sum(x[k] for x in audit["players"] if x["team"] == t) for k in ("offense_loss", "defense_loss")] for t in ("A101", "A104")}; assert abs(-lost["A101"][0] + lost["A104"][1] + lost["A104"][0] - lost["A101"][1] - audit["margin_delta"]) < .05      # the parts add up
    assert next(x for x in a["injury_report"] if x["position"] == "QB")["starting_qb"] and "quarterback Al Quinn" in a["drivers"][0] and "Covers" in a["drivers"][-1] and b["injury_report"] == [] and "couldn't check" in plain[0]["drivers"][2] and json.dumps([a, b], allow_nan=False)
    assert plain[0]["data_quality_badge"] == "missing_odds" and "starting_qb" not in rows[0]
    assert "no verified player availability report" in plain[0]["data_quality_reasons"]
    # regular defenders count a little, by their share of the tackles
    d2 = pd.concat([box, pd.DataFrame([dict(game_id=i, team_id=101, athlete_id=20 + k, athlete_name=f"Tackler N{chr(97 + k)}", totalTackles=n) for i in range(1, 6) for k, n in enumerate((15, 5, 10, 10, 10))])]); u2 = A.usage(d2, {str(i): f"2026-09-0{i}" for i in range(1, 6)})
    rep = [{"team": "A101", "player": "Tackler Na", "position": "LB", "status": "Out"}]; m2, t2, au = A.apply({"home": {"abbr": "A101", "id": 101}, "away": {"abbr": "A104", "id": 104}}, 7., 50., rep, u2)
    assert abs(m2 - (7 - 2 * .3)) < .02 and abs(t2 - (50 + 4.5 * (.3 - .075))) < .02 and au["players"][0]["status"] == "estimated" and "30% of the team's tackles this season" in au["players"][0]["reason"] and not any("no quantified" in x for x in au["limitations"])
    assert A.apply({"home": {"abbr": "A101", "id": 101}, "away": {"abbr": "A104", "id": 104}}, 7., 50., [{**rep[0], "status": "Questionable"}], u2)[0] == 7. - 2 * .3 * .3
    # men no box score covers are sized by how often they started
    G2 = {"home": {"abbr": "A101", "id": 101}, "away": {"abbr": "A104", "id": 104}}; rep = [{"team": "A101", "player": n, "position": q, "status": st} for n, q, st in (("Lyle Tackle", "LT", "Out"), ("Greg Guard", "LG", "Out"), ("Ben Bench", "C", "Out"), ("Unknown Guy", "RG", "Out"), ("Maybe Man", "RT", "Questionable"))]
    m3, t3, au = A.apply(G2, 7., 50., rep, use); assert (m3, t3) == (7., 50.) and "5 listed players have no quantified" in au["limitations"][0]
    ex = {"players": [{"team": "A101", "player": n, "unit": "offensive_line", "coverage": "prior_starts", "starts": k, "covered_games": 5, "start_share": k / 5} for n, k in (("Lyle Tackle", 5), ("Greg Guard", 5), ("Ben Bench", 1), ("Maybe Man", 5))]}
    m3, t3, au = A.apply_starts(G2, m3, t3, au, ex); assert abs(m3 - (7 - .8 - .12)) < .01 and abs(t3 - (50 - .8 * 1.8)) < .01 and "1 listed players have no quantified" in au["limitations"][0]
    by3 = {x["player"]: x for x in au["players"]}; assert "started 5 of his team's last 5 games" in by3["Lyle Tackle"]["reason"] and by3["Ben Bench"]["coverage"] == "not_a_regular" and by3["Unknown Guy"]["coverage"] == "impact_not_quantified"
    assert abs(sum(x["offense_loss"] + x["defense_loss"] for x in au["players"]) - .92) < .03 and abs(au["margin_delta"] + .92) < .01 and A.apply_starts(G2, 7., 50., A.apply(G2, 7., 50., rep, use)[2], None)[:2] == (7., 50.)
    # a player who is cleared stops counting, and results are graded against the version that made them
    saved = {"date": TODAY.isoformat(), "cards": [a]}; assert C.update("ncaaf", saved, games[:1], [], r, TODAY, NOW, {"1": []}, None, use)["cards"][0]["availability_adjustment"]["margin_delta"] == 0
    from models import college_availability as V
    led = V.grade({}, [{**a, "result": {"home_score": 30, "away_score": 20}}]); assert V.validation(led)["ncaaf"]["games"] == 1
    # the feeds spell some schools differently
    ev = lambda h, w: [{"id": 5, "home_team": h, "away_team": w, "commence_time": soon, "lines": ["x"]}]; g = {"start": soon, "home": {"name": "UConn Huskies", "short": "UConn", "abbr": "CONN"}, "away": {"name": "Duke Blue Devils", "short": "Duke", "abbr": "DUKE"}}
    assert C.match(g, ev("Connecticut Huskies", "Duke Blue Devils")) == (["x"], 5) and C.match(g, ev("Kansas Jayhawks", "Duke Blue Devils")) == ([], None)


def test_who_is_already_missing():
    import college_outs as A
    from college_units import exposure, groups, unit
    assert unit("LB/S") == "linebackers" and unit("K/KOS") == "special_teams" and unit("WR/PR") == "skill" and unit("IOL") == "offensive_line" and groups("LB/S") == {"linebackers", "secondary"} and unit("XX") is None
    t = lambda *a: datetime(*a, 17, tzinfo=timezone.utc)
    assert [A.qb_margin({"start": x}) for x in (t(2026, 12, 30), t(2027, 1, 9), t(2026, 12, 5), t(2026, 10, 3))] == [A.QB_BOWL, A.QB_BOWL, A.QB_MARGIN, A.QB_MARGIN] and A.qb_margin({}) == A.QB_MARGIN
    box = pd.DataFrame([dict(game_id=i, team_id=1, athlete_name=n) for i in range(1, 7) for n, upto in (("Anton Watt", 2), ("Steady Man", 6), ("Marty Brown", 1), ("Lee Same", 6)) if i <= upto]); rec = A.seen(box, {str(i): f"2026-09-{i:02}" for i in range(1, 7)})
    row = lambda n, p, w=1.: {"team": "LOU", "player": n, "position": p, "p_out": w, "coverage": "impact_not_quantified", "reason": ""}
    rows = [row("Anton Watt", "LB/S"), row("Steady Man", "CB"), row("CharMar “Marty” Brown", "RB"), row("Never Seen", "S"), row("Jon Same", "LB"), row("Big Guard", "OG"), row("Kick Er", "K"), row("Plays Fine", "S", 0)]
    out = A.settle_rest({"home": {"id": "1", "abbr": "LOU"}, "away": {"id": "2", "abbr": "AUB"}}, {"players": rows, "limitations": ["9 listed players have no quantified impact (x)"]}, rec); got = {r["player"]: r for r in out["players"]}
    assert "since Sep 2, so our rating already" in got["Anton Watt"]["reason"] and got["Steady Man"]["coverage"] == "small_role" and "Sep 1," in got["CharMar “Marty” Brown"]["reason"] and got["Never Seen"]["reason"].startswith("no stats this season")
    assert [n for n, r in got.items() if r["coverage"] == "impact_not_quantified" and r["p_out"]] == ["Jon Same", "Big Guard", "Kick Er"] and out["limitations"][0].startswith("3 listed players have no quantified impact")
    # men in the portal or questionable are looked up too, but the unit study still counts only those who are out
    hist = {"1": {"scheduled": 5, "covered": 5, "players": {"7": {"name": "Big Guard", "position": "OL"}}, "starts": [{"players": ["7"]}] * 5}}
    e = exposure({"home": {"id": "1", "abbr": "LOU"}, "away": {"id": "2", "abbr": "AUB"}}, [{"team": "LOU", "player": "Big Guard", "position": "IOL", "status": "In portal"}], hist); assert e["players"][0]["start_share"] == 1 and not e["units"]


def test_situations():
    now = datetime(2027, 1, 20, 17, tzinfo=timezone.utc); g = lambda neutral=False: {"home": {"id": "1", "short": "Home"}, "away": {"id": "2", "short": "Away"}, "neutral": neutral, "start": now}
    class Hoops: tired = {"2"}; games = {"1": 20, "2": 20}
    m, t, _ = C.situations("ncaab", g(), Hoops, 28.); assert abs(dict(m)["mismatch"] - .9) < 1e-9 and dict(m)["home"] == -.5 and dict(t) == {"tired_away": -1.25}
    m, t, _ = C.situations("ncaab", g(True), Hoops, -5.); assert m == [] and dict(t)["neutral"] == -1.6
    class Foot: games = {"1": 5, "2": 1}; prior_games = pd.DataFrame({"h": ["1", "2"], "a": ["8", "9"], "start": pd.to_datetime([now - timedelta(days=14), now - timedelta(days=7)], utc=True)})
    m, t, n = C.situations("ncaaf", g(), Foot, -34.); assert dict(m)["rest"] == .7 and dict(m)["home"] == .6 and abs(dict(m)["mismatch"] + .96) < 1e-9 and t == [] and "Home had a week off" in n["rest"]["text"]
    said = C.lost([{"offense_loss": 4., "defense_loss": 1.9}], ["Al Quinn"], "LOU", "AUB")["text"]; assert said == "Al Quinn. About 4.0 fewer points for LOU and 1.9 more for AUB."


def test_weather():
    from unittest import mock
    W = lambda **k: {"status": "outdoor", "roof": "open", "wind_speed_10m": 4, "precipitation_4h": 0., **k}; d = lambda **k: C.sky_delta(W(**k))[0]
    assert d() == .38 and C.sky_delta({"status": "indoor"})[0] == .38 and C.sky_delta(None) is None and C.sky_delta({"status": "forecast_unavailable"}) is None and C.sky_delta(W(wind_speed_10m=None)) is None
    assert d(wind_speed_10m=22.5, precipitation_4h=.2) == round(.38 - .14 * 16.5 - 7.9 * .2, 2) and d(wind_speed_10m=90, precipitation_4h=3) == -7 and d(roof="canopy", wind_speed_10m=12, precipitation_4h=1.) == .38
    assert d(wind_speed_10m=20) < d(wind_speed_10m=12) < d()
    now = datetime(2026, 12, 28, 15, tzinfo=timezone.utc); r = R.CollegeRating("ncaaf", season()[0], "2026-12-28"); a, b = [t for t in r.m if t != R.OTHER][:2]
    side = lambda i, x: dict(id=i, abbr=x, name=x, short=x, record="", rank=None, colors=[], score=None); g = dict(id="7", start=now + timedelta(hours=5), away=side(a, "A"), home=side(b, "B"), neutral=True, note="Bowl", status="STATUS_SCHEDULED", final=False, detail="")
    plain, wet = (C.build("ncaaf", copy.deepcopy(g), [], None, r, None, now, weather=w) for w in (None, W(wind_speed_10m=20, precipitation_4h=.1))); off = d(wind_speed_10m=20, precipitation_4h=.1)
    assert abs(wet["proj"]["total"] - plain["proj"]["total"] - off) < .011 and wet["proj"]["margin_home"] == plain["proj"]["margin_home"] and "football_inputs" not in plain
    t = wet["how"]["total"]; assert dict(t["pieces"])["weather"] == off and abs(t["start"] + sum(v for _, v in t["pieces"]) - wet["proj"]["total"]) < .02 and "20 mph wind and 0.10 inches of rain" in wet["how"]["notes"]["weather"]["text"]
    import football_challenger as F      # the research test swaps our weather piece for its own instead of adding a second one
    e = F.candidates(wet, {**W(wind_speed_10m=20), "temperature_2m": 50, "snowfall": 0, "precipitation": 0}); assert abs(e["weather"]["total"]["challenger"] - (plain["proj"]["total"] + .75 * F.weather_effect({**W(wind_speed_10m=20), "temperature_2m": 50, "snowfall": 0, "precipitation": 0})["total"])) < .02
    s = C.update("ncaaf", {}, [g], [], r, date(2026, 12, 28), now, sky={"7": W(wind_speed_10m=20)}); s = C.update("ncaaf", s, [g], [], r, date(2026, 12, 28), now, sky={}); assert s["cards"][0]["football_inputs"]["baseline_weather_delta"] == d(wind_speed_10m=20)
    with mock.patch("football_challenger.fetch_weather", side_effect=RuntimeError("down")): assert C.skies(C.to_check([g], now), now) == {}
    json.dumps(wet, allow_nan=False)


def test_moved_bowls():
    g=C.parse_scoreboard({"events":[event(1,"101","104",NOW+timedelta(hours=3))]})[0]
    ev={"id":77,"home_team":"School 101 Bears","away_team":"School 104 Bears","commence_time":g["start"],
        "lines":[quote("draftkings",sp=-9.5),quote("fanduel",sp=-9.0)]}
    assert C.moved_bowls([g],[ev],NOW)==[g]
    assert not C.moved_bowls([g],[{**ev,"lines":[quote("draftkings")]}],NOW)
    assert not C.moved_bowls([g],[ev],NOW+timedelta(hours=4))


def test_coach_news():
    import college_outs as A
    from unittest.mock import patch
    g={"id":"401915453","start":NOW+timedelta(hours=3),"note":"The Onion Holiday Bowl","away":{"id":"150","abbr":"DUKE"},"home":{"id":"12","abbr":"ARIZ"}}
    row={"team":"DUKE","name":"Walker Eget","pos":"QB","kind":"out","why":"Injured"}
    pages={"Covers":{"at":NOW.timestamp()-3600,"rows":[row]}}
    article={"description":"Duke quarterback Walker Eget will miss the Holiday Bowl, coach Manny Diaz confirmed.",
             "published":(NOW-timedelta(hours=2)).isoformat(),
             "links":{"web":{"href":"https://www.espn.com/college-football/story/_/id/50892953/sources-duke-qb-walker-eget-finger-holiday-bowl"}},
             "categories":[{"type":"team","sportId":23,"teamId":150},{"type":"athlete","sportId":23,"description":"Walker Eget"}]}
    checked=A.coach_news(pages,[g],[article],NOW)
    assert checked[g["id"]][0]["kind"]=="out" and not A.agree(pages)
    record=A.merge_coach_news({},checked,[g],NOW)
    report=A.game_reports(pages,record,[g],2026)[g["id"]]
    player=next(x for x in report if x["player"]=="Walker Eget")
    assert player["status"]=="Out" and len(player["source_checks"])==2 and player["source_checks"][1]["url"].startswith("https://www.espn.com/")
    margin,total,audit=A.apply(g,2.27,51.99,report,{"150":[("Walker Eget",.8276,0),("Dan Mahan",.1492,0)]})
    assert round(margin,2)==round(2.27+A.QB_BOWL*.8276,2) and round(total,2)==50.25 and audit["players"][0]["status"]=="estimated"
    backup={**article,"description":"Duke quarterback Walker Eget will miss the Holiday Bowl, coach Manny Diaz confirmed. Dan Mahan will make his first career start."}
    repl=A.coach_news(pages,[g],[backup],NOW)
    assert repl[g["id"]][0]["replacement"]["name"]=="dan mahan"
    assert A.game_reports(pages,A.merge_coach_news({},repl,[g],NOW),[g],2026)[g["id"]][0]["replacement"]["team_id"]=="150"
    for text in ("Dan Mahan might start.", "Dan Mahan will start practice.", "It is unclear whether Dan Mahan will start.", "Dan Mahan will make his first career start if healthy."):
        uncertain={**backup,"description":article["description"]+" "+text}
        candidate=A.coach_news(pages,[g],[uncertain],NOW)
        assert not candidate or not candidate[g["id"]][0].get("replacement")
    # Incorrect athlete, team, game, timing, uncertainty, or no named tracker do not establish an adjustment.
    bad=[{**article,"description":"Duke quarterback Walker Eget might miss the Holiday Bowl, coach Manny Diaz said."},
         {**article,"description":"Duke quarterback Walker Eget will miss the Military Bowl, coach Manny Diaz said."},
         {**article,"description":"Duke quarterback Walker Eget will miss the Holiday Bowl, per an unnamed tip."},
         {**article,"categories":article["categories"][:1]},
         {**article,"categories":[{"type":"team","sportId":23,"teamId":12},article["categories"][1]]},
         {**article,"published":(NOW+timedelta(minutes=1)).isoformat()}]
    assert all(not A.coach_news(pages,[g],[a],NOW) for a in bad)
    assert not A.coach_news({},[g],[article],NOW)
    # Rotation out of the feed does not erase a verified event; a later coach clearance is a conflict.
    assert A.merge_coach_news(record,{},[g],NOW)==record
    cleared={**article,"description":"Duke quarterback Walker Eget will play in the Holiday Bowl, coach Manny Diaz confirmed.","published":(NOW-timedelta(minutes=1)).isoformat()}
    new=A.merge_coach_news(record,A.coach_news(pages,[g],[cleared],NOW),[g],NOW)
    assert A.game_reports(pages,new,[g],2026)[g["id"]][0]["status"]=="Questionable"
    assert not A.merge_coach_news(record,{},[{**g,"start":NOW+timedelta(hours=4)}],NOW)
    # ESPN group ids are valid team identifiers even when athlete.team is absent.
    payload={"injuries":[{"id":"150","injuries":[{"athlete":{"displayName":"Walker Eget","position":{"abbreviation":"QB"}},"status":"Out","date":NOW.isoformat()}]}]}
    with patch.object(C.http,"get",return_value=payload):
        assert C.league_reports("ncaaf",[g],NOW)["DUKE"][0]["player"]=="Walker Eget"


def test_rosters():
    import college_rosters as B
    row = lambda gid, p, t, m, v: {"gid": gid, "p": p, "t": t, "min": m, "v": v}
    last = B.players(pd.DataFrame([row("1", "a", "X", 1000, 700), row("1", "b", "Y", 1000, 300), row("1", "c", "Y", 50, 90)]), {"X": 10., "Y": -5., "0": -30.})
    assert set(last) == {"a", "b"} and last["a"][1] > 0 > last["b"][1] and last["a"][2] == 10
    q = B.shares(pd.DataFrame([row("9", "a", "Y", 30, 0), row("9", "b", "Y", 30, 0), row("9", "new", "Y", 40, 0)]), last)      # a moved from X to Y
    assert abs(q.loc["Y", "tran"] - .3) < 1e-9 and abs(q.loc["Y", "new"] - .4) < 1e-9 and abs(q.loc["Y", "lvl"] - (.3 * 10 - .3 * 5)) < 1e-9
    s = B.state(); assert len(s["players"]) > 3000 and len(s["coef"]) == 6 and s["season"] == R.load_state()["ncaab"]["season"]
    good = B.start(q, {"m": {"Y": -5.}}, s["coef"])["Y"]; q["lvl"] += 5; assert B.start(q, {"m": {"Y": -5.}}, s["coef"])["Y"] > good      # better players, better start
    g, _ = season(); a, b = R.CollegeRating("ncaab", g, "2026-10-01"), R.CollegeRating("ncaab", g, "2026-10-01", None, {"101": 30.}); assert b.m["101"] > a.m["101"]



def test_short_basketball_check():
    """Between full checks, when lines go up, only tomorrow is looked at again and everything else is left alone."""
    from unittest import mock
    now, today = datetime(2026, 12, 26, 21, tzinfo=timezone.utc), TODAY; card = lambda s, i, day: {"sport": s, "event_id": i, "start_utc": f"2026-12-{day}T20:00:00+00:00"}; asked = []
    ago = lambda m: (now - timedelta(minutes=m)).isoformat(); saved = {"date": today.isoformat(), "checked": {"ncaab": ago(12)}, "games": [card("ncaab", "a", 27), card("ncaab", "b", 28), card("ncaaf", "f", 28)], "checks": [card("ncaab", "x", 27), card("ncaab", "y", 28), card("ncaaf", "z", 27)]}
    def board(sport, day): asked.append(day.isoformat()); return []
    run = lambda s, at: C.preview("ncaab", object(), today, at, s, {}, None, 2027)
    with mock.patch.object(C, "scoreboard", board):
        out = run(saved, now); assert asked == ["2026-12-27"], asked
        assert sorted(c["event_id"] for c in out["games"]) == ["b", "f"] and sorted(c["event_id"] for c in out["checks"]) == ["y", "z"]      # tomorrow was read again and had nothing
        assert out["checked"]["ncaab"] == ago(12) and out["quick"]["ncaab"] == now.isoformat(timespec="seconds"); assert run(out, now + timedelta(minutes=5)) is None
        asked.clear(); full = run(out, now + timedelta(minutes=14)); assert len(asked) == C.PREVIEW_DAYS["ncaab"] and [c["event_id"] for c in full["games"]] == ["f"]
        assert run({**saved, "checked": {"ncaab": (now - timedelta(hours=4, minutes=12)).isoformat()}}, now - timedelta(hours=4)) is None      # noon in the East


if __name__ == "__main__":
    test_short_basketball_check(); test_teams(); test_outs(); test_who_is_already_missing(); test_situations(); test_weather(); test_moved_bowls(); test_coach_news(); test_rosters(); print("college tests passed")
