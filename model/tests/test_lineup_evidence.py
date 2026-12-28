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
        self.assertEqual(pred(project(info,{"PHI":[{"player":"Backup Goalie","status":"Out"}]})),pred(base))
        self.assertIsNone(e._game_goalie(info,"BOS","home",date,now-timedelta(seconds=1),now))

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
