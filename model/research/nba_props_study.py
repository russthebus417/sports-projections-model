"""Do our player projections predict better than sportsbooks' prop lines, and does price shopping pay?

Fit before 2026-03-16, tested on everything after. Usage: python -m research.nba_props_study [fit|market]
"""
import json, sys, time
from datetime import date, timedelta
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd
from backtest import historical_data as H
from data import advanced
from models import nba_props as P
from models.nba_lineup import norm_name
ET, CUT = ZoneInfo("America/New_York"), "2026-03-16"
MISS = {"Out": 1., "Doubtful": .75, "Questionable": .5, "Probable": .1, "Available": 0.}

def features(lead=30):
    ys = range(2024, 2028)
    logs = pd.concat([advanced.nba_player_game_logs(y).assign(season=y) for y in ys])
    inj = pd.concat([advanced.nba_injury_report_archive(y)[["report_datetime", "current_status", "person_id", "game_id"]] for y in ys]).dropna()
    IJ = {int(k): v for k, v in inj.groupby("game_id")}
    g = H.load_multiseason_nba(); tip = {int(a): b for a, b in zip(g.game_id, g.scheduled_start_utc) if isinstance(b, str) or b == b}
    homes = dict(zip(g.game_id.astype(int), g.abbr_home))
    st, rows, nm = P.State(), [], {}
    for season, day, gid, box, names in P.box_scores(logs):
        if season == st.season and gid in homes:
            miss = {}
            rep = IJ.get(gid)
            if rep is not None and tip.get(gid):
                lim = (pd.Timestamp(tip[gid]).tz_convert(ET).tz_localize(None) - timedelta(minutes=lead)).isoformat()
                ok = rep[rep.report_datetime.astype(str) <= lim]
                if len(ok):
                    ok = ok[ok.report_datetime == ok.report_datetime.max()]
                    miss = {int(p): MISS.get(s, 0.) for p, s in zip(ok.person_id, ok.current_status)}
            a, b = box
            for t, o in ((a, b), (b, a)):
                b2b = st.last.get(t) == (date.fromisoformat(day) - timedelta(1)).isoformat()
                rn = {v: k for k, v in names[t].items()}
                for p, f in st.project(t, o, list(box[t]), miss, homes[gid] == t, b2b).items():
                    y = box[t][p]
                    rows.append((day, season, gid, t, p, rn[p], f["minutes"], y[0], *y[1:], *[v for s in P.STATS for v in f["x"][s]]))
        st.add_game(season, day, box)
    c = ["date", "season", "gid", "team", "pid", "name", "em", "am"] + ["y_" + s for s in P.STATS] + [f"{s}:{k}" for s in P.STATS for k in P.FEATURES]
    return pd.DataFrame(rows, columns=c)

def X(d, s): return d[[f"{s}:{k}" for k in P.FEATURES]].values

def fit(d):
    out = {}
    for s in P.STATS:
        x, y = X(d, s), d["y_" + s].values; b = np.zeros(x.shape[1]); b[1] = b[2] = 1.
        for _ in range(25):
            mu = np.exp(np.clip(x @ b, -6, 6)); W = mu / (1 + .1 * mu)
            step = np.linalg.solve(x.T @ (x * W[:, None]) + 1e-3 * np.eye(len(b)), x.T @ (W * (y - mu) / mu)); b += step
            if np.abs(step).max() < 1e-8: break
        mu = np.exp(x @ b); al = float((((y - mu) ** 2 - mu)).sum() / (mu ** 2).sum())
        out[s] = {"coef": [round(float(v), 4) for v in b], "alpha": round(max(al, .01), 4)}
    return out

if __name__ == "__main__":
    t = time.time(); d = features(); print("rows", len(d), "secs", round(time.time() - t))
    d.to_pickle("/tmp/feat.pkl"); f = fit(d[(d.date < CUT)]); print(json.dumps(f))
    te = d[d.date >= CUT]; print("test rows", len(te), "minutes MAE", round((te.em - te.am).abs().mean(), 2), "recent-minutes MAE", round((np.exp(te["pts:log_recent_minutes"]) - te.am).abs().mean(), 2))
    for s in P.STATS:
        mu = np.exp(X(te, s) @ np.array(f[s]["coef"])); base = np.exp(te[f"{s}:log_rate_long"] + te[f"{s}:log_recent_minutes"]); y = te["y_" + s]
        print(s, "rmse", round(float(np.sqrt(((y - mu) ** 2).mean())), 3), "simple avg", round(float(np.sqrt(((y - base) ** 2).mean())), 3), "bias", round(float((mu - y).mean()), 3))
