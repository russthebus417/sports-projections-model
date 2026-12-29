import unittest
from datetime import datetime,timezone,timedelta
import pandas as pd
from college_units import parse_starters,roster_names,exposure,pace_profiles,fetch_history,coaching_reports,record_pregame
from research.college_unit_impact import starter_groups,unit_feature,unit_rows
NOW=datetime(2026,12,28,20,tzinfo=timezone.utc)

def game():
    return {"id":"99","start":NOW+timedelta(hours=2),"note":"The Holiday Bowl","away":{"id":"1","abbr":"A"},"home":{"id":"2","abbr":"H"}}

def entry(i,start):
    return {"playerId":str(i),"athlete":{"$ref":f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/seasons/2026/athletes/{i}"},"displayName":f"Player {i}","starter":start,"didNotPlay":False}

def schedule():
    return pd.DataFrame([{"gid":str(i),"h":"1","a":"2","day":f"2026-12-{i:02}","start":pd.Timestamp(f"2026-12-{i:02}"),"season":2026} for i in range(1,10)])

class UnitTests(unittest.TestCase):
    def test_rosters_positive_only_and_ambiguous(self):
        payload={"entries":[entry(i,i<=22) for i in range(1,41)]}
        self.assertEqual(len(parse_starters(payload)),22)
        self.assertIsNone(parse_starters({"entries":[entry(i,False) for i in range(1,41)]}))
        self.assertIsNone(parse_starters({"entries":payload["entries"]+[entry(1,True)]}))
        self.assertIsNone(parse_starters({"entries":[{**entry(1,True),"didNotPlay":True}]+payload["entries"][1:]}))
        p=roster_names({"athletes":[{"items":[{"id":"1","fullName":"John Guard","position":{"abbreviation":"OG"}}]}]})
        self.assertEqual(p["1"]["name"],"John Guard")
    def test_fetch_and_exposure(self):
        g=game();r={"99":[{"team":"A","player":"John Guard","position":"OG","status":"Out"},{"team":"A","player":"Other Guard","position":"OG","status":"Out"},{"team":"A","player":"Unknown","position":"LB","status":"Out"}]}
        calls=[]
        def fetch(url,**kw):
            calls.append(url)
            if "/teams/" in url:return {"athletes":[{"items":[{"id":"1","fullName":"John Guard","position":{"abbreviation":"OG"}},{"id":"25","fullName":"Other Guard","position":{"abbreviation":"OG"}}]}]}
            return {"entries":[entry(i,i<=22) for i in range(1,41)]}
        data=fetch_history([g],r,schedule(),"2026-12-08",NOW,fetch=fetch)
        self.assertEqual(data["1"]["games"],["3","4","5","6","7"])
        self.assertEqual(len(calls),6)
        a=exposure(g,r["99"],data)
        p=a["players"];self.assertEqual(p[0]["starts"],5);self.assertEqual(p[1]["starts"],0)
        self.assertEqual(p[2]["coverage"],"unknown");self.assertFalse(a["points_applied"])
        self.assertEqual(a["units"][0]["recent_regulars_out"],1)
        partial={"1":{**data["1"],"covered":4}}
        self.assertEqual(exposure(g,r["99"],partial)["players"][0]["coverage"],"partial_history")
    def test_pace_no_future_or_missing_box(self):
        games=schedule();rows=[]
        for i in range(1,10):
            for t in (1,2):
                rows.append({"game_id":i,"team_id":t,"completion_attempts":"15/30","rushing_attempts":30 if i<=5 else (40 if i<=8 else 99),"total_yards":350})
        raw=pd.DataFrame(rows)
        p=pace_profiles(raw,games,"2026-12-09",["1"])
        self.assertEqual(p["1"]["change"],10)
        self.assertEqual(p["1"]["recent_offensive_plays"],70)
        self.assertEqual(pace_profiles(raw[raw.game_id!=4],games,"2026-12-09",["1"]),{})
    def test_historical_continuity_not_dnp(self):
        pos=["QB"]+["OG"]*5+["WR"]*5+["DE"]*4+["LB"]*3+["CB"]*4
        raw=pd.DataFrame([{"game_id":1,"team_id":1,"athlete_id":i+1,"starter":True,"did_not_play":False,"position_abbreviation":p} for i,p in enumerate(pos)])
        h=starter_groups(raw)[("1","1")]
        current=dict(h);current.pop("2");current["99"]="offensive_line"
        f=unit_feature([h]*5,current);self.assertAlmostEqual(f["offensive_line"],1)
        self.assertEqual(f["defensive_line"],0)
        self.assertIsNone(unit_feature([h]*4,current))
        self.assertEqual(starter_groups(raw.assign(position_abbreviation="")), {})
    def test_coach_only_explicit_game(self):
        g=game();article={"description":"The interim head coach will call plays in the Holiday Bowl.","published":(NOW-timedelta(hours=1)).isoformat(),"links":{"web":{"href":"https://www.espn.com/college-football/story/1"}},"categories":[{"type":"team","teamId":1,"sportId":23}]}
        self.assertEqual(coaching_reports([g],[article],NOW)["99"][0]["team"],"A")
        for text in ("The interim head coach might call plays in the Holiday Bowl.","The interim head coach will call plays in the Rose Bowl.","A player will miss the Holiday Bowl, coach said."):
            self.assertFalse(coaching_reports([g],[{**article,"description":text}],NOW))
    def test_pregame_freeze_and_grade(self):
        g={"sport":"ncaaf","event_id":"99","start_utc":(NOW+timedelta(hours=1)).isoformat(),"snapshot_captured_at":NOW.isoformat(),"status":"STATUS_SCHEDULED","home":{"abbr":"H"},"away":{"abbr":"A"},"proj":{"margin_home":4,"total":50},"availability_adjustment":{"pace_context":{"A":{"change":10}}}}
        state=record_pregame({},[g],[],NOW)
        final={**g,"status":"STATUS_FINAL","result":{"home_score":24,"away_score":17},"snapshot_captured_at":(NOW+timedelta(hours=2)).isoformat(),"proj":{"margin_home":8,"total":51}}
        state=record_pregame(state,[final],[],NOW+timedelta(hours=2))
        self.assertEqual(state["graded"],1);self.assertEqual(state["games"]["99"]["forecast"]["margin_home"],4)
        self.assertEqual(state["games"]["99"]["errors"],{"margin":3,"total":-9})
        self.assertFalse(record_pregame({},[final],[],NOW+timedelta(hours=2))["games"])

if __name__=="__main__":unittest.main()
