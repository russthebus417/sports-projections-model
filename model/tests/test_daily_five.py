import unittest
from datetime import datetime,timedelta

import daily_five as F
import prop_calibration as C

NOW = datetime(2026,12,30,11,5,tzinfo=F.ET)
START = NOW.replace(hour=22)


def sample(now,n=8):
    b = dict(generated_at=now.isoformat(),games={},top={},game_info={})
    dash = {"slate":[]}
    for i in range(n):
        name = f"Player {i}"
        key = f"nba:{i}"
        books = [dict(book=x,over=105 if x=="A" else -110,under=-110,line=15.5) for x in "ABC"]
        m = dict(n=3,line=15.5,p_over=.49,books=books,proj=17)
        b["games"][key] = {name:dict(stats=dict(pts=m),team="H")}
        b["game_info"][key] = dict(start_utc=START.isoformat(),home="H",away="A")
        b["top"][key] = [dict(player=name,side="over",price=105,line=15.5,stat="pts",ours=.68-.01*i,
                              proj=17,team="H",book="A")]
        dash["slate"].append(dict(sport="nba",event_id=str(i),start_utc=START.isoformat()))
    return b,dash


class Study(unittest.TestCase):
    def test_lock_and_next_day(self):
        state = {}
        for hour,minute,n in [(10,59,0),(11,5,1),(11,27,1),(17,45,4),(20,29,4),(20,38,5)]:
            now = NOW.replace(hour=hour,minute=minute)
            b,d = sample(now)
            out = F.update(state,b,{},d,now)
            self.assertEqual(len(out["today"]),n)
        self.assertEqual(len({p["game"] for p in out["today"]}),5)
        first = state["picks"][0]
        self.assertEqual(first["entry"],NOW.isoformat())
        self.assertEqual(first["peers"],.5)
        self.assertAlmostEqual(first["probability"],.545)
        self.assertEqual(first["price"],105)
        for p in (.33,.5,.51,.6,.72):
            limit = F.floor_price(p)
            self.assertGreaterEqual(F.dec(limit)*p,1.02-1e-10)
            self.assertLess(F.dec(-101 if limit == 100 else limit-1)*p,1.02)
        later = NOW+timedelta(days=1)
        self.assertFalse(F.update(state,b,{},d,later)["today"])
        self.assertEqual(len(state["picks"]),5)

    def test_stale_and_held(self):
        b,d = sample(NOW,1)
        for age in (16, -1):
            s = {}
            b["generated_at"] = (NOW-timedelta(minutes=age)).isoformat()
            self.assertFalse(F.update(s,b,{},d,NOW)["windows"])
        b,d = sample(NOW,1)
        b["top"]["nba:0"][0]["held"] = True
        self.assertFalse(F.update({},b,{},d,NOW)["today"])
        b,d = sample(NOW,1)
        self.assertFalse(F.update({},b,{"kinds":{"nba:pts":{"status":"paused"}}},d,NOW)["today"])
        d["slate"][0]["injury_report"] = [dict(player="Player 0",status="Out")]
        self.assertFalse(F.update({},b,{},d,NOW)["today"])
        b,d = sample(NOW,1)
        b["top"]["nba:0"][0]["price"] = 120
        self.assertFalse(F.update({},b,{},d,NOW)["today"])
        b,d = sample(START-timedelta(minutes=20),1)
        self.assertFalse(F.update({},b,{},d,START-timedelta(minutes=20))["today"])

    def test_grade_original_price_close_and_no_leakage(self):
        state = {}
        b,d = sample(NOW,1)
        F.update(state,b,{},d,NOW)
        later = START-timedelta(minutes=10)
        b["generated_at"] = later.isoformat()
        b["games"]["nba:0"]["Player 0"]["stats"]["pts"].update(p_over=.56,proj=22)
        F.update(state,b,{},d,later)
        final = {"games":{"nba:0":{"final":{"Player 0":{"pts":17}}}}}
        for _ in range(2):
            out = F.update(state,b,final,d,START+timedelta(hours=3))
            self.assertEqual(out["records"]["nba"]["w"],1)
            self.assertAlmostEqual(out["records"]["nba"]["units"],1.05)
            self.assertAlmostEqual(out["records"]["nba"]["cv"],.56*2.05-1)
            self.assertEqual(out["calibration"]["nba:pts"]["n"],1)
            self.assertAlmostEqual(out["calibration"]["nba:pts"]["brier"]["market"],.51**2)

    def test_fit_prior_and_minimum_days(self):
        days = {"nba:pts":{f"2026-12-{i:02}":dict(n=5,xx=.05,xy=.05) for i in range(1,21)}}
        self.assertEqual(C.fit(days,"2026-12-20")["nba:pts"],.25)
        self.assertAlmostEqual(C.fit(days,"2026-12-21")["nba:pts"],.625)
        self.assertEqual(C.interval([dict(n=1,a=1)]*20,lambda r:r["a"]),[1,1])

    def test_nhl_separate_raw_and_current(self):
        pair = C.probabilities("nhl","sog",dict(proj=3,p_over=.5,n=4,line=2.5),F.clv_gate.alphas())
        self.assertNotEqual(pair[0],pair[1])
        self.assertFalse(C.probabilities("nhl","sog",dict(proj=3,p_over=.5,n=1,line=2.5),{}))


if __name__=="__main__":
    unittest.main()
