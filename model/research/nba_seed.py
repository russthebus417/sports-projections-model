"""NBA past lines on the LIVE lineup model (injury report as of 30 minutes before tip), and this season's starting record.
Also: which news makes the books' number better than ours? How far the line sits from us on nights when our known absences are big."""
import traceback, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.past_lines import ratings
from research.underdogs import fitsd
def main():
    from models import nba_lineup as N
    from research.nba_lineup_study import build, market
    d = market(build(30)); d = d[d.line.notna()].copy(); c = N.COEF; g = lambda k: d["h_" + k] - d["a_" + k]
    mine = c[0] + c[1] * g("b2b") + c[2] * g("t34") + c[3] * g("rest") + c[4] * g("flat") + c[5] * g("recent") + c[6] * g("usual") + c[7] * g("lineup"); d["om"] = .9 * mine + .1 * d.elo; d["cm"] = -d.line; d["h"], d["a"] = d.home, d.away; d = d.sort_values("date", kind="stable").reset_index(drop=True); d["d"] = d.cm - d.om
    rm = lambda x: round(float(np.sqrt((x ** 2).mean())), 3); say("rows", len(d), "miss", rm(d.margin - d.om), "close", rm(d.margin - d.cm), "distance", rm(d.d))
    for half in (10, 15, 30):
        for s in (.35, .5, .7):
            r = np.concatenate([ratings(q.reset_index(drop=True), "d", half, 1., -1, 0) for _, q in d.groupby("season", sort=True)]); q = d.sort_values("season", kind="stable").assign(r=np.nan_to_num(r)); f = q.om + s * q.r; gain = (q.margin - q.om) ** 2 - (q.margin - f) ** 2; lo, hi = boot(gain.values, q.date.values); k = f - q.cm; w = (q.margin > 0).values * 1.
            say("live lineup model half", half, "share", s, "miss", rm(q.margin - q.om), "->", rm(q.margin - f), "close", rm(q.margin - q.cm), f"gain {gain.mean():+.3f} ({lo:+.3f} to {hi:+.3f})", gain.groupby(q.season).mean().round(2).to_dict(), "distance", rm(q.d), "->", rm(k), "underdog side", round(float((q.om - q.cm)[q.cm != 0].mul(np.sign(q.cm)).lt(0).mean()), 2), "->", round(float(k.mul(np.sign(q.cm)).lt(0).mean()), 2), "slope", round(float(np.polyfit(f, q.margin, 1)[0]), 3), "win sd", fitsd(f.values, w))
    t = pd.read_csv(D / "pastlines_nba_total_ot.csv"); t = t[t.date >= "2026-10-01"]; T = {(x.date, x.h, x.a): x.ct - x.ot for x in t.itertuples()}; z = d[d.date >= "2026-10-01"]; out = [["nba", f"r{i}", x.date, x.h, x.a, round(float(x.d), 1), (lambda v: None if v is None or v != v else round(float(v), 1))(T.get((x.date, x.h, x.a))), None] for i, x in enumerate(z.itertuples())]; say("seed rows", len(out), "with totals", sum(o[6] is not None for o in out), "mean total gap", round(float(np.nanmean([o[6] if o[6] is not None else np.nan for o in out])), 2)); j = json.dumps(out, separators=(",", ":"))
    for i in range(0, len(j), 3000): say("SEED", f"{i // 3000:04d}|" + j[i:i + 3000] + "|")
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
