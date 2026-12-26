"""Fit and test the NFL and NHL player projections. NFL 2026 weeks 16+ are never scored."""
import io, json, sys, time
from datetime import date, timedelta
import numpy as np, pandas as pd
from data import http
from models import skill_props as K
from models.nba_lineup import norm_name
import config
NV = "https://github.com/nflverse/nflverse-data/releases/download/"; SDV = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nhl_skater_boxscores/skater_box_{}.csv"
CUT_NHL = "2026-03-16"; NFL_TEST = 2026
MISS = {"Out": 1.0, "Doubtful": 0.8, "Questionable": 0.25}
def csv(u): return pd.read_csv(io.BytesIO(http.get(u, as_json=False, cache_seconds=86400, timeout=120)), low_memory=False)
def nfl_features():
    ys = range(2023, 2027); st = pd.concat([csv(NV + f"stats_player/stats_player_week_{y}.csv") for y in ys]); sn = pd.concat([csv(NV + f"snap_counts/snap_counts_{y}.csv") for y in ys])
    inj = pd.concat([csv(NV + f"injuries/injuries_{y}.csv") for y in ys]); g = csv(NV + "schedules/games.csv"); g = g[g.season >= 2023]
    bad = lambda d: (d.season == 2026) & (d.week >= 16); st, sn, inj, g = (d[~bad(d)] for d in (st, sn, inj, g))
    I = {}
    for s, w, p, r in zip(inj.season, inj.week, inj.gsis_id, inj.report_status):
        if r in MISS: I.setdefault((s, w), {})[p] = MISS[r]
    G = {}
    for r in g.itertuples():
        a, h = config.norm_nfl(r.away_team), config.norm_nfl(r.home_team); G[(r.season, r.week, h)] = (r.gameday, -r.spread_line, r.total_line, True); G[(r.season, r.week, a)] = (r.gameday, r.spread_line, r.total_line, False)
    S, rows = K.NflState(), []
    for season, week, games in K.nfl_weeks(st, sn):
        if season >= 2024:
            for team, (opp, pl) in games.items():
                day, sp, tot, home = G[(season, week, team)]; ok = sp == sp and tot == tot
                f = S.project(team, opp, list(pl), I.get((season, week), {}), tot if ok else None, sp if ok else None, home)
                for pid, x in f.items():
                    for s, v in x.items(): rows.append((season, week, day, team, pid, norm_name(pl[pid][0]), s, pl[pid][2][s], S.p[pid].slow[s] / S.p[pid].ns, *v))
        S.add_week(season, games)
    return pd.DataFrame(rows, columns=["season", "week", "date", "team", "pid", "name", "stat", "y", "avg", *K.NFL_FEATURES])
def nhl_features():
    b = pd.concat([csv(SDV.format(y)) for y in range(2024, 2028)]); S, rows = K.NhlState(), []
    for season, day, gid, box, home in K.nhl_games(b):
        if season >= 2025:
            a, c = box
            for t, o in ((a, c), (c, a)):
                b2b = S.last_day.get(t) == (date.fromisoformat(day) - timedelta(1)).isoformat()
                for pid, x in S.project(t, o, list(box[t]), t == home, b2b).items():
                    for s, v in x.items(): rows.append((season, 0, day, t, pid, norm_name(box[t][pid][0]), s, box[t][pid][2][s], S.p[pid].slow[s] / S.p[pid].ns, *v))
        S.add_game(season, day, box)
    return pd.DataFrame(rows, columns=["season", "week", "date", "team", "pid", "name", "stat", "y", "avg", *K.NHL_FEATURES])
def fit(d, feats):
    x, y = d[list(feats)].values, d.y.values; b = np.zeros(x.shape[1]); b[1] = b[3] = 1.; pen = np.eye(len(b)) * 3.; pen[0, 0] = 0; b0 = b.copy(); b0[0] = 0
    for _ in range(60):
        mu = np.exp(np.clip(x @ b, -6, 7)); phi = 1.
        W = mu / (1 + mu * .05); step = np.linalg.solve(x.T @ (x * W[:, None]) + pen, x.T @ (W * (y - mu) / mu) - pen @ (b - b0)); b += np.clip(step, -1, 1)
        if np.abs(step).max() < 1e-8: break
    return b
def table(mu, y, bins=6, q=60):
    edges = np.quantile(mu, np.linspace(0, 1, bins + 1)); c, R = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (mu >= a) & (mu <= b); c.append(round(float(np.exp(np.log(mu[m]).mean())), 2)); R.append([round(float(v), 3) for v in np.quantile(y[m] / mu[m], (np.arange(q) + .5) / q)])
    return {"centers": c, "ratios": R}
def fit_all(d, feats, tr):
    P = {}
    for s in d.stat.unique():
        a = d[(d.stat == s) & tr]; b = fit(a, feats); mu = np.exp(a[list(feats)].values @ b); y = a.y.values; P[s] = {"coef": [round(float(v), 4) for v in b]}
        if s.endswith("yds"): P[s]["table"] = table(mu, y)
        else: P[s]["alpha"] = round(max(float(((y - mu) ** 2 - mu).sum() / (mu ** 2).sum()), .01), 4)
    return P
def split(sport, d): return (d.season < NFL_TEST) if sport == "nfl" else (d.date < CUT_NHL)
if __name__ == "__main__":
    for sport, mk, F in (("nfl", nfl_features, K.NFL_FEATURES), ("nhl", nhl_features, K.NHL_FEATURES)):
        t = time.time(); d = mk(); tr = split(sport, d); P = fit_all(d, F, tr); print("PROP", sport, "rows", len(d), "secs", round(time.time() - t))
        for s in P:
            e = d[(d.stat == s) & ~tr]; mu = np.exp(e[list(F)].values @ np.array(P[s]["coef"])); r = lambda p: round(float(np.sqrt(((e.y - p) ** 2).mean())), 3)
            print("PROP", sport, s, "fit", int(((d.stat == s) & tr).sum()), "test", len(e), "rmse", r(mu), "plain average", r(e.avg), "bias", round(float((mu - e.y).mean()), 3), P[s]["coef"], P[s].get("alpha"))
