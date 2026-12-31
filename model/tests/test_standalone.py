from __future__ import annotations
import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch
import config
import standalone

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
START = NOW + timedelta(hours=4)


def card(sport="nba", event="1"):
    return {"sport":sport,"event_id":event, "start_utc":START.isoformat(),
            "snapshot_captured_at":NOW.isoformat(),"status":"STATUS_SCHEDULED",
            "home":{"abbr":"H"}, "away":{"abbr":"A"}, "model_version":"test",
            "proj":{"margin_home":3,"total":220,"home_win_prob":.6},
            "markets":[{"market":"spread","consensus":{"line":None},"books":[]}]}


def dash(slate=(), recent=(), mode="standalone"):
    return {"meta":{"automation":{"mode":mode}},"slate":list(slate),"recent":list(recent)}


class StandaloneTests(unittest.TestCase):
    def test_opt_in(self):
        with patch.dict(os.environ, {"RUSSDEX_STANDALONE":"1"}):
            self.assertTrue(config.standalone_predictions())
        with patch.dict(os.environ, {"RUSSDEX_STANDALONE":"0"}):
            self.assertFalse(config.standalone_predictions())

    def test_accept_without_quotes_and_freeze_first(self):
        g=card()
        ledger=standalone.update(dash([g]),{},NOW)
        self.assertEqual(ledger["games"]["nba:1"]["forecast"]["total"],220)
        g["proj"]["total"]=240
        standalone.update(dash([g]),ledger,NOW+timedelta(minutes=1))
        self.assertEqual(ledger["games"]["nba:1"]["forecast"]["total"],220)

    def test_reject_contaminated_ordinary_results_and_late(self):
        with self.assertRaises(ValueError):
            standalone.update(dash([card()], mode="free_scheduled"),{},NOW)
        g=card(); g["markets"][0]["consensus"]["line"]=-3
        self.assertFalse(standalone.update(dash([g]),{},NOW)["games"])
        g=card(); g["past_lines"]={"margin":1}
        self.assertFalse(standalone.update(dash([g]),{},NOW)["games"])
        self.assertFalse(standalone.update(dash([card()]),{},START)["games"])
        g=card(); g["carried_snapshot"]=True
        self.assertFalse(standalone.update(dash([g]),{},NOW)["games"])

    def test_grade_only_exact_official_final(self):
        g=card(); state=standalone.update(dash([g]),{},NOW)
        g["result"]={"home_score":113,"away_score":109}
        g["status"]="STATUS_IN_PROGRESS"
        standalone.update(dash(recent=[g]),state,START)
        self.assertNotIn("result",state["games"]["nba:1"])
        g["status"]="STATUS_FINAL"
        shifted=deepcopy(g); shifted["start_utc"]=(START+timedelta(minutes=5)).isoformat()
        standalone.update(dash(recent=[shifted]),state,START+timedelta(hours=3))
        self.assertNotIn("result",state["games"]["nba:1"])
        standalone.update(dash(recent=[g]),state,START+timedelta(hours=3))
        row=standalone.summarize(state)["sports"]["nba"]
        self.assertEqual(row["winner_accuracy"],1)
        self.assertEqual(row["margin"]["mae"],1)
        self.assertEqual(row["total"]["rmse"],2)
        self.assertEqual(row["brier"],.16)

    def test_late_forecast_paired_and_frozen(self):
        g=card(); state=standalone.update(dash([g]),{},NOW)
        late=deepcopy(g); late["proj"]["margin_home"]=7
        late["snapshot_captured_at"]=(NOW+timedelta(hours=1)).isoformat()
        standalone.update(dash([late]),state,NOW+timedelta(hours=2))
        for patch_data in ({"model_version":"other"}, {"start_utc":(START+timedelta(hours=1)).isoformat()},
                           {"carried_snapshot":True}, {"alerts":["price"]}):
            invalid={**g,**patch_data,"snapshot_captured_at":(NOW+timedelta(hours=2)).isoformat()}
            standalone.update(dash([invalid]),state,NOW+timedelta(hours=3))
        standalone.update(dash([g]),state,START)
        g.update(status="STATUS_FINAL",result={"home_score":110,"away_score":103})
        standalone.update(dash(recent=[g]),state,START+timedelta(hours=4))
        report=standalone.summarize(state)
        pair=report["paired_pregame_updates"]["nba"]
        self.assertEqual(pair["first"]["margin"]["mae"],4)
        self.assertEqual(pair["latest"]["margin"]["mae"],0)
        self.assertEqual(report["sports"]["nba"]["margin"]["mae"],4)

    def test_final_status_survives_recent_export(self):
        import dashboard
        from unittest.mock import Mock
        from datetime import date
        g=card(); g.update(event_id="1",status="STATUS_SCHEDULED",markets=[])
        con=Mock(); con.execute.return_value.fetchall.return_value=[g]
        results={("nba","1"):{"result_state":"final","home_score":110,"away_score":103}}
        with patch.object(dashboard,"_latest_snapshot",return_value=None), patch.object(dashboard,"build_card",return_value={**g,"result":results[("nba","1")]}):
            recent=dashboard._recent_finals(con,["nba"],date(2027,1,1),{},results)
        self.assertEqual(recent[0]["status"],"STATUS_FINAL")
        state=standalone.update(dash([g]),{},NOW)
        standalone.update(dash(recent=recent),state,START+timedelta(hours=4))
        self.assertEqual(state["games"]["nba:1"]["result"]["home"],110)

    def test_soccer_draw_and_ufc_rounds(self):
        s=card("soccer"); s["proj"]={"margin_home":0,"total":2.3,"home_win_prob":.3,"draw_prob":.4,"away_win_prob":.3}
        u=card("ufc"); u["proj"]={"margin_home":None,"total":2,"home_win_prob":.7}
        state=standalone.update(dash([s,u]),{},NOW)
        s.update(status="STATUS_FINAL",result={"home_score":1,"away_score":1})
        u.update(status="STATUS_FINAL",result={"home_score":1,"away_score":0,"total_rounds":1.5})
        standalone.update(dash(recent=[s,u]),state,START+timedelta(hours=3))
        out=standalone.summarize(state)["sports"]
        self.assertEqual(out["soccer"]["winner_accuracy"],1)
        self.assertEqual(out["ufc"]["total"]["mae"],.5)
        self.assertEqual(out["ufc"]["margin"]["n"],0)

if __name__ == "__main__":
    unittest.main()

