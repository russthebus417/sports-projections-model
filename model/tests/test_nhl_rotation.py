import unittest
import numpy as np

from models import nhl_rotation as R
from research.nhl_rotation_study import replay,summarize,stat_rate


def boxes():
    usual={p:("F",15.) for p in range(1,13)}
    usual.update({p:("D",20.) for p in range(13,19)})
    absent={**usual,2:("F",22.),19:("F",8.)}
    absent.pop(1)
    return R.normalize(usual),R.normalize(absent)


class RotationTests(unittest.TestCase):
    def test_position_budgets_and_known_absences(self):
        usual,absent=boxes()
        history=[usual,absent,usual,absent,usual,absent,usual,usual,usual]
        result=R.predict(history,{1})
        self.assertGreater(result["evidence"]["weight"],0)
        self.assertNotIn(1,result["replacement"])
        self.assertGreater(result["replacement"][19],result["recent"][19])
        for variant in ("season","recent","replacement"):
            self.assertAlmostEqual(sum(result[variant].values()),300.)
            self.assertAlmostEqual(sum(m for p,m in result[variant].items() if 13<=p<=18),120.)

    def test_no_oracle_signal_in_prior_prediction(self):
        usual,absent=boxes()
        history=[usual,absent,usual,absent,usual,absent,usual,usual]
        result=R.predict(history)
        self.assertEqual(result["recent"],result["replacement"])
        self.assertEqual(result["evidence"]["weight"],0.)
        self.assertEqual(R.established_absences(history,set(absent)),{1})

    def test_invalid_box_rejected(self):
        self.assertFalse(R.normalize({1:("F",18.)}))
        b,_=boxes();b[1]=("G",15.)
        self.assertFalse(R.normalize(b))

    def test_no_same_day_update_and_real_metrics(self):
        usual,absent=boxes()
        games=[]
        for i,g in enumerate([usual,absent,usual,absent,usual,absent,usual,usual,absent,usual]):
            stat={p:(m,np.asarray([m/5,m/20,m/30])) for p,(_,m) in g.items()}
            games.append((f"2026-01-{i+1:02d}",i,[("T",(g,stat))]))
        cases=replay(games)
        self.assertEqual(len(cases["prior_only"]),2)
        self.assertEqual(len(cases["actual_absence_oracle_analog_changed"]),1)
        self.assertIn("minute_reallocation_mae",summarize(cases["prior_only"]))
        self.assertGreater(summarize(cases["prior_only"])["player_games"],0)
        # Additional same-date game must not provide history to the other.
        games[9]=(games[8][0],*games[9][1:])
        self.assertEqual(len(replay(games)["prior_only"]),2)

    def test_rates_strictly_prior(self):
        entries=[(i,20.,np.array([2.,1.,.5])) for i in range(3)]+[(3,20.,np.array([20.,20.,20.]))]
        np.testing.assert_allclose(stat_rate(entries,3),[.1,.05,.025])


if __name__=="__main__":
    unittest.main()
