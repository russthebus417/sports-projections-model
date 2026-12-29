"""Offline guards for dated secondary reports and replacement minutes."""
from datetime import datetime,timedelta,timezone
import unittest
import pandas as pd
import college_basketball_health as H
from models import college_availability as A
NOW=datetime(2026,12,29,15,tzinfo=timezone.utc)
G={"id":"900","start":NOW+timedelta(hours=3),"home":{"id":"1","abbr":"A","name":"Alpha Tigers"},"away":{"id":"2","abbr":"B","name":"Beta Bears"}}
def section(team,day="Dec 28",status="Out"):
    return f'<section><tr><td class="covers-CoversSeasonInjuries-teamNameColumn">{team}</td></tr><tr><td><a href="/sport/basketball/ncaab/players/123/alex-starter">Alex Starter</a></td><td>G</td><td><b>{status} - Knee</b><br>(Mon, {day})</td><td></td></tr></section>'
def page(day="Dec 28",title="Dec 29, 2026"):
    return f'<title>College Basketball Injury Full Report for {title}</title>'+section("Alpha Tigers",day)+''.join(section(f"School {i}") for i in range(100))
def history():
    names=["Alex Starter","Bench One","Bench Two","Bench Three","Bench Four","Bench Five","Bench Six"]
    mins=[32,31,30,29,28,26,24]
    games=pd.DataFrame([{"gid":str(i),"day":f"2026-12-{i+20:02d}","start":pd.Timestamp(f"2026-12-{i+20:02d}"),"h":"1","a":"2"} for i in range(1,7)])
    box=pd.DataFrame([{"gid":str(i),"t":"1","p":str(j),"name":n,"min":m,"pts":20 if j==0 else 7,"ast":2,"reb":4,"v":28 if j==0 else 10} for i in range(1,7) for j,(n,m) in enumerate(zip(names,mins))])
    return games,box
class Tests(unittest.TestCase):
    def test_realistic_schema_freshness_identity(self):
        parsed=H.parse_page(page(),NOW)
        self.assertEqual(len(parsed),101)
        self.assertIsNone(H.parse_page(page(title="Dec 25, 2026"),NOW))
        self.assertIsNone(H.parse_page("<title>Full Report for Dec 29, 2026</title>",NOW))
        games,box=history()
        h,ids=H.player_histories(box,games,"2026-12-26",["1","2"])
        self.assertEqual(len(h["1"]),5)
        self.assertEqual(h["2"],[None]*5)
        snap={"checked_at":NOW.isoformat(),"teams":parsed}
        r=H.reports([G],snap,ids,NOW)["900"][0]
        self.assertEqual(r["player_id"],"espn:0")
        self.assertEqual(A.probability(r),.5)
        self.assertFalse(r["report_stale"])
        self.assertFalse(H.reports([G],snap,{"2":ids["1"]},NOW))
        stale=H.reports([G],{**snap,"teams":H.parse_page(page("Dec 7"),NOW)},ids,NOW)["900"][0]
        self.assertTrue(stale["report_stale"])
        self.assertEqual(A.apply("ncaab",G,4,150,[stale],h,NOW)[:2],(4,150))
        self.assertFalse(H.reports([G],{**snap,"checked_at":(NOW-timedelta(hours=1)).isoformat()},ids,NOW))
    def test_minutes_pilot_and_no_double_count(self):
        games,box=history()
        h,ids=H.player_histories(box,games,"2026-12-26",["1"])
        snap={"checked_at":NOW.isoformat(),"teams":H.parse_page(page(),NOW)}
        r=H.reports([G],snap,ids,NOW)["900"][0]
        m,t,a=A.apply("ncaab",G,4,150,[r],h,NOW)
        self.assertLess(m,4)
        self.assertTrue(a["replacement_pilot"])
        self.assertAlmostEqual(t,a["replacement_baseline"]["total"],places=3)
        replacement=a["players"][0]["replacement"]
        self.assertEqual(replacement["expected_minutes"],32)
        self.assertAlmostEqual(sum(p["extra_minutes"] for p in replacement["replacement_pool"]),32)
        self.assertEqual(A.apply("ncaab",G,4,150,[{**r,"already_in_rating":True}],h,NOW)[:2],(4,150))
        self.assertIsNone(H.replacement_value("alexstarter",h["1"][:4],set()))
        missing=box[~((box.gid=="4")&(box.p=="0"))]
        incomplete,_=H.player_histories(missing,games,"2026-12-26",["1"])
        self.assertFalse(A.apply("ncaab",G,4,150,[r],incomplete,NOW)[2].get("replacement_pilot"))
        self.assertFalse(A.apply("ncaab",G,4,150,[r,{**r,"player":"Bench One"}],h,NOW)[2].get("replacement_pilot"))
    def test_fetch_failure_never_retimestamps(self):
        saved=H.refresh({},NOW,fetch=lambda _:page(),permitted=lambda _:True)
        def fail(_):raise OSError()
        later=H.refresh(saved,NOW+timedelta(minutes=20),fetch=fail,permitted=lambda _:True)
        self.assertEqual(saved["checked_at"],later["checked_at"])
        self.assertNotIn("teams",H.refresh(saved,NOW+timedelta(hours=1),fetch=fail,permitted=lambda _:True))
if __name__=="__main__":unittest.main()
