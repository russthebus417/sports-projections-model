import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest import mock
from zoneinfo import ZoneInfo
import config
from data import nhl as api
from data.types import Game, TeamSide
from models.base import GameContext
from models.nhl import NHLEngine
from dashboard import _live_player_inputs
from news_review import evidence
from ice_diamond_challenger import candidates

class LineupEvidenceTest(unittest.TestCase):
    def test_provider_game_identity_and_duplicates(self):
        def game():
            return {"homeTeamAbbreviation":"PHI", "awayTeamAbbreviation":"BOS", "homeGoalieName":"Backup Goalie", "homeNewsStrengthName":"Confirmed", "awayGoalieName":"Away Goalie", "awayNewsStrengthName":"Likely"}
        def read(games):
            raw = '<script id="__NEXT_DATA__">'+json.dumps({"props":{"pageProps":{"data":games}}})+'</script>'
            with mock.patch.object(api.http, "get", return_value=raw):
                return api.dailyfaceoff_starting_goalies("2026-12-28")
        r=read([game()])
        self.assertEqual((r["PHI"]["opponent"],r["PHI"]["side"],r["PHI"]["status"]),("BOS","home","confirmed"))
        self.assertEqual(r["BOS"]["status"],"expected")
        self.assertFalse(read([game(), game()]))

    def test_confirmed_goalie_reruns_distribution_and_fallback_guards(self):
        e=NHLEngine(season=2026)
        team={"games":20.,"xgf60":2.5,"xga60":2.5,"pp_xgf60":7.5,"pk_xga60":7.5,"finishing":0.,"pp_minutes":6.6,"pk_minutes":6.6}
        e._team_ratings={"teams":{"PHI":team,"BOS":team},"lg_xgf60":2.5,"lg_pp":7.5,"lg_pk":7.5}
        e._goalies={"PHI":[{"name":"Usual Goalie","gsax60":.3,"shots":550},{"name":"Backup Goalie","gsax60":-.3,"shots":250}],
                    "BOS":[{"name":"Away Goalie","gsax60":0.,"shots":550}]}
        now=datetime.now(timezone.utc); start=now+timedelta(hours=2)
        date=start.astimezone(ZoneInfo(config.LOCAL_TZ)).date().isoformat()
        g=Game(sport="nhl",event_id="2",home=TeamSide("PHI","PHI","P"),away=TeamSide("BOS","BOS","B"),start_utc=start)
        info={"name":"Backup Goalie","status":"confirmed","opponent":"BOS","side":"home","game_date":date,"source":"Daily Faceoff","reported_at":now.isoformat()}
        def project(r, injuries=None):
            with mock.patch.object(e,"_is_b2b",return_value=False),mock.patch.object(e,"_get_dailyfaceoff",return_value={"PHI":r}),mock.patch.object(e,"_research_skater_rows",return_value={}),mock.patch.object(e,"_research_form",return_value=None):
                return e.project_raw(g,GameContext(injuries=injuries or {}))
        base=project(None); confirmed=project(info)
        self.assertEqual(base.adjustments["goalies"]["PHI"]["status"],"expected")
        self.assertEqual(confirmed.adjustments["goalies"]["PHI"]["status"],"confirmed")
        self.assertLess(confirmed.home_win_prob,base.home_win_prob)
        self.assertGreater(confirmed.proj_total,base.proj_total)
        self.assertLess(confirmed.proj_margin_home,base.proj_margin_home)
        test=confirmed.adjustments["nhl_research"]["expected_goalie_baseline"]
        self.assertAlmostEqual(test["margin_delta"],base.proj_margin_home-confirmed.proj_margin_home,places=2)
        def pred(p):return p.proj_margin_home,p.proj_total,p.home_win_prob
        for bad in ({"status":"expected"},{"opponent":"NYR"},{"side":"away"},{"game_date":"2000-01-01"},{"reported_at":(now+timedelta(hours=1)).isoformat()},{"name":"Not Rated"}):
            self.assertEqual(pred(project({**info,**bad})),pred(base))
        both=project({**info,"status":"expected","agreed":True}).adjustments["goalies"]["PHI"]      # two sources expect the backup: mostly him
        self.assertEqual((both["name"],both["status"],both["gsax60"]),("Backup Goalie","expected",round(.8*-.3+.2*.3,4)))
        self.assertEqual(project({**info,"source":"ESPN","reported_at":None}).adjustments["goalies"]["PHI"]["status"],"confirmed")
        self.assertEqual(pred(project(info,{"PHI":[{"player":"Backup Goalie","status":"Out"}]})),pred(base))
        self.assertIsNone(e._game_goalie(info,"BOS","home",date,now-timedelta(seconds=1),now))

    def test_first_source_to_confirm_counts(self):
        a={"PHI":{"name":"A One","status":"expected","source":"Daily Faceoff"},"BOS":{"name":"Same Man","status":"expected","source":"Daily Faceoff"},"NYR":{"name":"C","status":"confirmed","source":"Daily Faceoff"}}
        b={"PHI":{"name":"B Two","status":"confirmed","source":"ESPN"},"BOS":{"name":"Samé Man","status":"expected","source":"ESPN"},"NYR":{"name":"D","status":"confirmed","source":"ESPN"},"LAK":{"name":"E","status":"expected","source":"ESPN"}}
        with mock.patch.object(api,"dailyfaceoff_starting_goalies",return_value=a),mock.patch.object(api,"espn_starting_goalies",return_value=b): r=api.starting_goalies("2026-12-28")
        self.assertEqual((r["PHI"]["source"],r["BOS"].get("agreed"),r["NYR"]["name"],r["LAK"].get("agreed")),("ESPN",True,"C",None))
        side=lambda ha,t,n,k:{"homeAway":ha,"team":{"abbreviation":t},"probables":[{"name":"probableStartingGoalie","athlete":{"displayName":n},"status":{"type":k}}]}
        with mock.patch.object(api.http,"get",return_value={"events":[{"id":"7","competitions":[{"competitors":[side("home","PHI","Ann","confirmed"),side("away","BOS","Bob","expected")]}]}]}): e=api.espn_starting_goalies("2026-12-28")
        self.assertEqual((e["PHI"]["name"],e["PHI"]["opponent"],e["PHI"]["status"],e["BOS"]["side"]),("Ann","BOS","confirmed","away"))

    def test_nba_cards(self):
        from data import nba_lineups as N
        man=lambda n,pos="",st="Active",k="Confirmed":{"playerName":n,"position":pos,"rosterStatus":st,"lineupStatus":k,"timestamp":"2026-12-29T18:31:00"}
        full=[man(f"S {i}","PG") for i in range(5)]+[man(f"B {i}") for i in range(4)]+[man("Al Star",st="Inactive")]; soon=[man(f"E {i}","C",k="Expected") for i in range(5)]
        cards=N.parse({"games":[{"awayTeam":{"teamAbbreviation":"CHI","players":soon},"homeTeam":{"teamAbbreviation":"ATL","players":full}}]},"2026-12-29")
        g=Game(sport="nba",event_id="2",home=TeamSide("ATL","ATL","A"),away=TeamSide("CHI","CHI","C"),start_utc=datetime(2026,12,30,0,0,tzinfo=timezone.utc))
        inj={"ATL":[{"player":"Al Star","status":"Questionable","detail":"Knee"},{"player":"S 1","status":"Questionable"},{"player":"B 2","status":"Out"}],"CHI":[{"player":"E 1","status":"Questionable"}]}
        shown=N.merge_game(g,inj,cards); st={x["player"]:x["status"] for x in inj["ATL"]}
        self.assertEqual(st,{"Al Star":"Out","S 1":"Available","B 2":"Out"}); self.assertEqual(inj["CHI"][0]["status"],"Questionable")
        self.assertEqual((shown["ATL"]["confirmed"],shown["CHI"]["confirmed"],len(shown["CHI"]["starters"])),(True,False,5)); self.assertEqual(N.merge_game(g,{},{}),{})
        g.start_utc+=timedelta(days=1); old={"ATL":[{"player":"S 1","status":"Questionable"}]}; N.merge_game(g,old,cards); self.assertEqual(old["ATL"][0]["status"],"Questionable")      # yesterday's card

    def test_input_labels_and_no_double_count(self):
        p=_live_player_inputs("nba",{"home_injury_details":[{"player":"Unknown","applied_pts":0,"source":"unmatched_lineup_history"},{"player":"Known","applied_pts":1.4,"source":"lineup_model"}]},"PHI","BOS")
        self.assertIsNone(p["teams"]["PHI"]["players"][0]["component_points"])
        self.assertEqual(p["teams"]["PHI"]["players"][1]["component_points"],1.4)
        self.assertEqual(evidence({"player_inputs":p})["live_player_inputs"],p)
        x={"goalie_confirmation_in_live":True,"home_goalie":{"delta":.2},"away_goalie":{"delta":0},"expected_goalie_baseline":{"margin_delta":.3,"total_delta":-.3}}
        g={"sport":"nhl","proj":{"margin_home":1.,"total":6.},"ice_diamond_inputs":x}
        self.assertNotIn("nhl_goalies",candidates(g))
        self.assertAlmostEqual(candidates(g)["nhl_expected_goalies"]["margin"]["challenger"],1.3)

    def test_market_listing_or_assumed_goalie_is_not_starter_news(self):
        import line_insights as L
        from tests.test_line_insights import game, T0
        g=game()
        g["drivers"]=["ATL QB First Name expected to start, going by sportsbooks' player lines"]
        rec=L.new_record(g); L.observe(rec,g,T0)
        g["drivers"]=["ATL QB Other Name expected to start, going by sportsbooks' player lines"]
        L.observe(rec,g,T0+timedelta(minutes=15))
        self.assertFalse(any(x["kind"]=="starter" for x in rec["events"]))
        g=game(sport="nhl"); rec=L.new_record(g)
        def starter(name,status,source):
            g["line_context"]={"starters":{"ATL":{"role":"goalie","name":name,"status":status,"source":source}}}
        starter("First Goalie","expected","MoneyPuck"); L.observe(rec,g,T0)
        starter("Other Goalie","expected","MoneyPuck"); L.observe(rec,g,T0+timedelta(minutes=15))
        self.assertFalse(any(x["kind"]=="starter" for x in rec["events"]))
        starter("Confirmed Goalie","confirmed","Daily Faceoff reported confirmation + MoneyPuck rating"); L.observe(rec,g,T0+timedelta(minutes=30))
        self.assertTrue(any(x["kind"]=="starter" and x["evidence"]=="confirmed" for x in rec["events"]))

if __name__=="__main__":unittest.main()
