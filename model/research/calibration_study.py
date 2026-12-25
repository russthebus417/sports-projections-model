"""Make NHL and MLB projections better calibrated.

Corrects the projected total and margin with a straight-line fit on games before the test window, then checks the
test window. "level" also re-centres on the league's recent scoring, using only earlier games.
"""
from __future__ import annotations
import json, traceback
import numpy as np
from models.distributions import conditional_win_prob, game_pmfs, settle_spread, settle_total
from research import full_model_study as F
from research.edge_study import boot, ll

real = F.probs


def capture(sport, mh, ma, odds):
    out = real(sport, mh, ma, odds)
    pm = game_pmfs(sport, mh - ma, mh + ma, proj_home_score=mh, proj_away_score=ma)
    out["mu"] = (mh, ma, sum(k * v for k, v in pm["total_pmf"].items()), sum(k * v for k, v in pm["margin_pmf"].items()))
    return out


def rolling(x, dates, n=400):
    """Average of the previous n games, excluding the same day."""
    c = np.concatenate([[0], np.cumsum(x)]); first = np.searchsorted(dates, dates)
    return np.array([(c[i] - c[max(0, i - n)]) / (i - max(0, i - n)) if i >= 50 else np.nan for i in first])


def study(sport, rows, name):
    rows = sorted(rows, key=lambda r: r["date"]); cut = F.TEST_START[sport]
    d = np.array([r["date"] for r in rows]); mu = np.array([r["models"][name]["mu"] for r in rows])
    T, M = np.array([r["final"][0] + r["final"][1] for r in rows]), np.array([r["final"][0] - r["final"][1] for r in rows])
    f = d < cut; pt, pm = mu[:, 2], mu[:, 3]
    lt, lp = rolling(T, d), rolling(pt, d); ok = ~np.isnan(lt)
    fit = lambda x, y: np.linalg.lstsq(np.c_[np.ones(len(x)), x], y, rcond=None)[0]
    at, bt = fit(pt[f], T[f]); am, bm = fit(pm[f], M[f]); bl = fit((pt - lp)[f & ok], (T - lt)[f & ok])[1]
    bt, bl = np.clip([bt, bl], 0, 1); at = T[f].mean() - bt * pt[f].mean()
    print(f"FIT {sport} {name} " + json.dumps({"n": [int(f.sum()), int((~f).sum())], "avg_total_actual": [round(float(T[s].mean()), 3) for s in (f, ~f)], "avg_total_model": [round(float(pt[s].mean()), 3) for s in (f, ~f)],
          "total_line": [round(float(at), 4), round(float(bt), 4)], "level_slope": round(float(bl), 4), "margin_line": [round(float(am), 4), round(float(bm), 4)]}), flush=True)
    variants = {"now": (pt, pm), "total line": (at + bt * pt, pm), "total level": (np.where(ok, lt + bl * (pt - lp), at + bt * pt), pm),
                "total+margin line": (at + bt * pt, am + bm * pm), "total level+margin line": (np.where(ok, lt + bl * (pt - lp), at + bt * pt), am + bm * pm)}
    loss = {}
    for v, (vt, vm) in variants.items():
        res = {k: np.full(len(rows), np.nan) for k in ("ml", "spread", "total")}
        for i, r in enumerate(rows):
            t, m = mu[i, 0] + mu[i, 1] + vt[i] - pt[i], mu[i, 0] - mu[i, 1] + vm[i] - pm[i]
            p = real(sport, max(1., (t + m) / 2), max(1., (t - m) / 2), r["odds"])
            for k in res:
                if k in r["y"] and k in p: res[k][i] = ll(np.array(p[k]), r["y"][k])
        loss[v] = res
        out = {"total_miss": [round(float(np.abs(vt - T)[s].mean()), 3) for s in (f, ~f)]}
        for k in res:
            for lab, s in (("fit", f), ("test", ~f)):
                g = s & ~np.isnan(res[k]); out[f"{k}_{lab}"] = round(float(res[k][g].mean()), 5)
                if v != "now" and lab == "test": out[f"{k}_gain_ci"] = boot((res[k] - loss["now"][k])[g], d[g])
        print(f"CAL {sport} {name} | {v} | " + json.dumps(out), flush=True)


if __name__ == "__main__":
    F.probs = capture
    rec = F.record
    F.record = lambda date, odds, hs, as_, models: {**rec(date, odds, hs, as_, models), "final": (hs, as_)}
    for sp, fn, names in (("nhl", F.nhl_rows, ("live", "usual goalie+last season")), ("mlb", F.mlb_rows, ("live", "pitcher+team last season"))):
        try:
            rows = fn()
            for n in names: study(sp, rows, n)
        except Exception:
            print("ERROR", sp, traceback.format_exc()[-1500:], flush=True)
