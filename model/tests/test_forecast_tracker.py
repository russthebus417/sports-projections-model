import unittest
from datetime import datetime,timezone
from forecast_tracker import update,comparison,blend
class TrackerTest(unittest.TestCase):
    def g(self):
        return {"sport":"ncaaf","event_id":"1","start_utc":"2026-12-26T20:00:00Z","snapshot_captured_at":"2026-12-26T16:00:00Z",
                "away":{"abbr":"UVA"},"home":{"abbr":"NU"},"proj":{"margin_home":3.6,"total":46.7,"home_win_prob":.59},
                "model_weight":{"spread":0,"total":0,"moneyline":0},"markets":[
                    {"market":"spread","consensus":{"line":-1.0}},{"market":"total","consensus":{"line":45.5}},
                    {"market":"moneyline","consensus":{"fair_prob_b":.5}}]}
    def time(self,h): return datetime(2026,12,26,h,tzinfo=timezone.utc)
    def test_zero_weight(self):
        c=comparison(self.g());self.assertEqual(c["win"]["model"],.59); self.assertEqual(c["win"]["calibrated"],.5)
        self.assertEqual(c["margin"]["market"],1.0);self.assertEqual(c["total"]["calibrated"],45.5)
    def test_freeze_and_grade(self):
        g=self.g();d,ledger=update({"slate":[g]}, {},self.time(17))
        g["proj"]["margin_home"]=12;g["model_weight"]["spread"]=1
        _,ledger=update({"slate":[g]},ledger,self.time(18))
        self.assertEqual(ledger["games"]["ncaaf:1"]["metrics"]["margin"]["model"],3.6)
        g["result"]={"home_score":24,"away_score":20}
        d,ledger=update({"recent":[g]},ledger,self.time(23))
        self.assertEqual(d["forecast_tracker"]["sports"]["ncaaf"]["margin"],{"n":1,"model":.4,"market":3.,"calibrated":3.})
        self.assertEqual(d["forecast_tracker"]["sports"]["ncaaf"]["win"]["market"],25.)
    def test_reject_future_or_missing_snapshot(self):
        g=self.g();_,l=update({"slate":[g]}, {},self.time(16).replace(hour=15));self.assertFalse(l["games"])
        _,l=update({"slate":[g]}, {},self.time(20));self.assertFalse(l["games"])
        del g["snapshot_captured_at"];_,l=update({"slate":[g]}, {},self.time(17));self.assertFalse(l["games"])
    def test_fixed_weights_use_frozen_common_cohort(self):
        g=self.g()
        d,ledger=update({"slate":[g]}, {},self.time(17))
        self.assertAlmostEqual(g["forecast_comparison"]["win"]["experimental"],blend(.59,.5,.15,True))
        self.assertAlmostEqual(g["forecast_comparison"]["total"]["experimental"],45.68)
        g["proj"]["margin_home"]=50; g["model_weight"]["spread"]=1
        g["result"]={"home_score":24,"away_score":20}
        d,l=update({"recent":[g]},ledger,self.time(23))
        trials=d["forecast_tracker"]["weight_study"]
        self.assertEqual(trials["weights"],[0,5,10,15,25,50,100])
        t=trials["sports"]["ncaaf"]["margin"]
        self.assertEqual(t["n"],1)
        self.assertEqual(t["errors"]["0"],3.)
        self.assertEqual(t["errors"]["100"],.4)
        self.assertEqual(t["errors"]["15"],2.61)
        self.assertEqual(t["gain_vs_market"]["15"],.39)
        self.assertEqual(t["closer_than_market"]["15"],1)
        self.assertEqual(d["forecast_tracker"]["sports"]["ncaaf"]["margin"]["calibrated"],3.)
        # Old records lack an experimental field; saved raw/market pairs suffice.
        l["games"]["ncaaf:1"]["metrics"]["margin"].pop("experimental")
        d,_=update({"recent":[g]},l,self.time(23))
        self.assertEqual(d["forecast_tracker"]["weight_study"]["sports"]["ncaaf"]["margin"],t)
    def test_model_version_is_frozen_and_unknown_not_backfilled(self):
        g=self.g(); g["model_version"]="first"
        _,ledger=update({"slate":[g]}, {},self.time(17))
        g["model_version"]="second"
        _,ledger=update({"slate":[g]}, ledger,self.time(18))
        r=ledger["games"]["ncaaf:1"]["metrics"]
        self.assertEqual(r["margin"]["model_version"],"first")
        r["total"].pop("model_version")
        g["result"]={"home_score":24,"away_score":20}
        d,_=update({"recent":[g]},ledger,self.time(23))
        versions=d["forecast_tracker"]["by_model_version"]["ncaaf"]
        self.assertEqual(versions["first"]["margin"]["experimental"],2.61)
        self.assertEqual(versions["unrecorded"]["total"]["n"],1)
        self.assertNotIn("second",versions)
    def test_soccer_three_way_brier_and_frozen_weights(self):
        g=self.g(); g["sport"]="soccer"
        g["markets"][-1]["model"]={"prob_b":.3,"prob_draw":.4,"prob_a":.3}
        g["markets"][-1]["consensus"]={"fair_prob_b":.3,"fair_prob_draw":.25,"fair_prob_a":.45}
        _,l=update({"slate":[g]}, {}, self.time(17))
        v=l["games"]["soccer:1"]["metrics"]["win"]
        self.assertEqual(v["model3"],[.3,.4,.3])
        g["markets"][-1]["model"]={"prob_b":.8,"prob_draw":.1,"prob_a":.1}
        g["result"]={"home_score":1,"away_score":1}
        d,l=update({"recent":[g]},l,self.time(23))
        r=d["forecast_tracker"]["sports"]["soccer"]["win"]
        self.assertAlmostEqual(r["model"],27.)
        self.assertAlmostEqual(r["market"],42.75)
        self.assertEqual(r["calibrated"],r["market"])
        study=d["forecast_tracker"]["weight_study"]["sports"]["soccer"]["win"]
        self.assertEqual(study["errors"]["100"],27.)
        self.assertEqual(study["errors"]["0"],42.75)
        # Missing historic draw probabilities must not be fabricated from the final card.
        for k in ("model3","market3","calibrated3"): v.pop(k)
        d,_=update({"recent":[g]},l,self.time(23))
        self.assertNotIn("win",d["forecast_tracker"]["sports"]["soccer"])
        self.assertIn("total",d["forecast_tracker"]["sports"]["soccer"])

    def test_archive_recovery_requires_matching_timestamp_and_probabilities(self):
        import soccer_outcomes as sx
        k, snapshots = next(iter(sx.archive().items()))
        ts, r = next(iter(snapshots.items()))
        self.assertIsNotNone(sx.recover(k,ts,r["model"][0],r["market"][0]))
        self.assertIsNone(sx.recover(k,ts,r["model"][0]+.01,r["market"][0]))
        self.assertIsNone(sx.recover(k,"2000-01-01T00:00:00Z",r["model"][0],r["market"][0]))

    def test_price_benchmark_and_factor_are_frozen_separately(self):
        from forecast_tracker import diagnostic_scores
        g=self.g(); g["sport"]="nba"
        c=g["markets"][0]["consensus"]; c.update(line=-1.5, fair_value=.4, n_books=3)
        g["markets"][1]["consensus"].update(fair_value=46.,n_books=1)
        g["pre_sim_win_prob"]=.65
        _,l=update({"slate":[g]}, {}, self.time(17))
        r=l["games"]["nba:1"]; self.assertEqual(r["metrics"]["margin"]["market"],1.5)
        self.assertEqual(r["price_metrics"]["margin"]["market"],.4)
        self.assertNotIn("total",r["price_metrics"])
        self.assertEqual(r["factor_metrics"]["nba_probability"]["pre_sim"],.65)
        c["fair_value"]=4.;g["pre_sim_win_prob"]=.9
        _,l=update({"slate":[g]},l,self.time(18))
        self.assertEqual(r["price_metrics"]["margin"]["market"],.4)
        g["result"]={"home_score":24,"away_score":20};g["status"]="STATUS_IN_PROGRESS"
        _,l=update({"recent":[g]},l,self.time(22));self.assertEqual(diagnostic_scores(r),({},{}))
        g["status"]="STATUS_FINAL";g["start_utc"]="2026-12-26T21:00:00Z"
        _,l=update({"recent":[g]},l,self.time(23));self.assertEqual(diagnostic_scores(r),({},{}))
        g["start_utc"]="2026-12-26T20:00:00Z"
        _,l=update({"recent":[g]},l,self.time(23))
        price,factor=diagnostic_scores(r)
        self.assertAlmostEqual(price["margin"]["market"],3.6)
        self.assertAlmostEqual(price["margin"]["posted_line"],2.5)
        self.assertAlmostEqual(factor["nba_probability"]["pre_sim"],12.25)

    def test_low_scoring_benchmark_requires_book_only_estimate(self):
        from forecast_tracker import price_comparison
        g=self.g();g["sport"]="nhl"
        g["markets"][0]["consensus"].update(fair_value=.2,n_books=3)
        self.assertEqual(price_comparison(g,comparison(g)),{})
        g["score_benchmark"]={"spread":{"fair_value":.7,"n_books":3}}
        self.assertEqual(price_comparison(g,comparison(g))["margin"]["market"],.7)

    def test_cbb_mismatch_ablation(self):
        from forecast_tracker import diagnostic_scores
        g=self.g();g["sport"]="ncaab";g["how"]={"total":{"start":40.,"total":46.7,"pieces":[["mismatch",2.],["other",4.7]]}}
        _,l=update({"slate":[g]}, {}, self.time(17));r=l["games"]["ncaab:1"]
        self.assertAlmostEqual(r["factor_metrics"]["cbb_mismatch"]["half"],45.7)
        g["result"]={"home_score":24,"away_score":20}
        _,l=update({"recent":[g]},l,self.time(23))
        _,f=diagnostic_scores(r);self.assertAlmostEqual(f["cbb_mismatch"]["none"],.7)

    def test_missing_and_blend(self):
        g=self.g();g["model_weight"].pop("moneyline")
        self.assertIsNone(comparison(g)["win"]["calibrated"])
        self.assertGreater(blend(.7,.5,.4,True),.5);self.assertLess(blend(.7,.5,.4,True),.7)
if __name__=="__main__":unittest.main()
