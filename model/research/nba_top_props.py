"""Which way of choosing three props per game has paid? Rules fixed in advance, best price at the main line."""
import json
from collections import defaultdict
import numpy as np, pandas as pd
from data import espn, http
from models import nba_props as P
from models.nba_lineup import norm_name
from research.nba_props_study import CUT, ET, X, features, fit
from research.nba_props_market import BOOKS, J, dec, roi
from research.edge_study import expit, logit
def probe():
    import requests, config
    for sp, path in (("nhl", "hockey/nhl"), ("mlb", "baseball/mlb"), ("nba", "basketball/nba"), ("nfl", "football/nfl")):
        try:
            j = http.get(f"https://site.api.espn.com/apis/v2/sports/{path}/standings"); c = j["children"][0]
            while "standings" not in c: c = c["children"][0]
            e = c["standings"]["entries"][0]; print("PROP standings", sp, j.get("season"), [x["name"] for x in j["children"]], len(c["standings"]["entries"]), e["team"]["abbreviation"], {(s.get("name") or s.get("type")): s.get("displayValue") for s in e["stats"]})
        except Exception as x: print("PROP standings", sp, repr(x)[:300])
    for sp, ev in (("nba", "401910187"), ("nfl", "401873145"), ("nhl", "401892994")):
        try:
            s = espn.summary(sp, ev); print("PROP sum", sp, list(s)); print("PROP ats", json.dumps(s.get("againstTheSpread"))[:900]); print("PROP last5", json.dumps(s.get("lastFiveGames"))[:700]); print("PROP series", json.dumps(s.get("seasonseries"))[:500])
        except Exception as x: print("PROP sum", sp, repr(x)[:200])
    H = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
    for t in ["30_anytime_goal_scorer","31_shots_on_goal","32_goals","280_points","279_assists","280_points_1","38_goaltender_saves","33_points","34_assists","30_shots_on_goal","37_saves"]:
        for d in ("20261226", "20261223"):
            r = requests.get("https://api.actionnetwork.com/web/v2/scoreboard/nhl/markets", params={"customPickTypes": "core_bet_type_" + t, "date": d}, headers=H, timeout=30)
            try: j = r.json(); print("PROP nhl", t, d, r.status_code, len(j.get("players") or []), {b: len((m.get("event") or {}).get("core_bet_type_" + t) or []) for b, m in (j.get("markets") or {}).items()})
            except Exception: print("PROP nhl", t, r.status_code)
    r = requests.get("https://api.actionnetwork.com/web/v1/games/props/types", headers=H, timeout=30); print("PROP types", r.status_code, r.text[:300])
    r = requests.get("https://api.actionnetwork.com/web/v2/scoreboard/nhl", params={"date": "20261226"}, headers=H, timeout=30).json(); print("PROP nhlkeys", [k for k in r], json.dumps(r.get("market_rules") or {})[:1500])
if __name__ == "__main__":
    d = features(); f = fit(d[d.date < CUT]); al = {s: f[s]["alpha"] for s in P.STATS}
    for s in P.STATS: d["mu_" + s] = np.exp(X(d, s) @ np.array(f[s]["coef"]))
    d = d.sort_values(["pid", "date"]).reset_index(drop=True)
    q = pd.read_csv("research/data/props_nba.csv.gz"); q = q[q.book.isin(BOOKS)]
    q["date"] = pd.to_datetime(q.start, utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); q["name"] = q.player.map(norm_name)
    q["o"], q["u"] = q.over.map(dec), q.under.map(dec); q["tot"] = 1 / q.o + 1 / q.u; q = q[q.tot.between(1, 1.12)]; q["p"] = 1 / q.o / q.tot
    ix = {(a, b): i for i, (a, b) in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(z, -1) for z in zip(q.date, q.name)]; q = q[q.i >= 0]
    Y = {s: d["y_" + s].values for s in P.STATS}; pid, season, D, G = d.pid.values, d.season.values, d.date.values, d.gid.values; out = []
    for (i, s), g in q.groupby(["i", "stat"]):
        g = g.assign(z=(g.p - .5).abs()).sort_values("z").drop_duplicates("book"); L = float(g.line.value_counts().index[0]); at = g[g.line == L]
        if len(at) < 3: continue
        prev = [Y[s][j] for j in range(max(0, i - 10), i) if pid[j] == pid[i] and season[j] == season[i]]
        if len(prev) < 10: continue
        pm = expit(logit(at.p.values).mean()); mp = P.prob_over(d["mu_" + s].values[i], al[s], L); y = Y[s][i]; h = np.mean([v > L for v in prev])
        for over in (True, False):
            col = at.o if over else at.u; b = at.loc[col.idxmax()]; o = float(col.max()); oth = at[at.book != b.book]; po = expit(logit(oth.p.values).mean())
            pk = (lambda v: v if over else 1 - v); win = y > L if over else y < L
            out.append((D[i], G[i], pid[i], s, over, o, 0. if y == L else o - 1 if win else -1., pk(po) * o - 1, pk(mp) - pk(pm), h if over else np.mean([v < L for v in prev]), pk(pm), y != L and win))
    r = pd.DataFrame(out, columns="date gid pid stat over o ret price gap hit pm win".split()); J("sides", len(r), "all", round(float(r.ret.mean()), 4))
    r = r[(r.o <= 2.6) & (r.o >= 1.6)]
    rules = {"gap": r.assign(k=r.gap), "price": r[r.price > .0].assign(k=r.price), "price+agree": r[(r.price > 0) & (r.gap > 0)].assign(k=r.price), "price+gap+form": r[(r.price > 0) & (r.gap > .03) & (r.hit >= .6)].assign(k=r.price), "last10": r.assign(k=r.hit),
             "last10+agree": r[(r.gap > .03)].assign(k=r.hit), "agree+notbad": r[(r.price > -.01) & (r.gap > .03)].assign(k=r.gap)}
    for name, z in rules.items():
        t = z.sort_values("k", ascending=False).drop_duplicates(["gid", "pid"]).groupby("gid").head(3)
        for lab, w in (("fit", t[t.date < CUT]), ("test", t[t.date >= CUT])):
            roi(list(zip(w.ret, w.date)), f"top3 {name} {lab} won {w.win.mean():.3f} expected {w.pm.mean():.3f}")

    # How strong is a play? Put the price and our projection together into one chance, fitted on the earlier games only, then see whether bigger expected returns really paid more.
    lg = lambda v: logit(np.clip(v, .02, .98)); r["mp"] = (r.gap + r.pm).clip(.02, .98)
    a = r[(r.date < CUT)]; bb = np.zeros(3); XX = np.column_stack([np.ones(len(a)), lg(a.pm.values), lg(a.mp.values)]); w = a.win.astype(float).values
    for _ in range(50): p_ = expit(XX @ bb); bb += np.linalg.solve(XX.T @ (XX * (p_ * (1 - p_))[:, None]) + 1e-6 * np.eye(3), XX.T @ (w - p_))
    print("PROP mix", [round(float(v), 5) for v in bb]); r["c"] = expit(np.column_stack([np.ones(len(r)), lg(r.pm.values), lg(r.mp.values)]) @ bb); r["ev"] = r.c * r.o - 1
    z = r[(r.price > -.01) & (r.gap > .03)].sort_values("gap", ascending=False).drop_duplicates(["gid", "pid"]).groupby("gid").head(3)
    for lab, t in (("fit", z[z.date < CUT]), ("test", z[z.date >= CUT])):
        print("PROP quantiles", lab, t.ev.quantile([.1, .2, .4, .6, .8, .9]).round(4).tolist(), "gap", t.gap.quantile([.2, .4, .6, .8]).round(3).tolist())
        for k, E in (("ev", (-9, 0, .01, .02, .03, .05, 9)), ("gap", (.03, .06, .09, .12, .16, 9))):
            for lo, hi in zip(E, E[1:]):
                q_ = t[(t[k] >= lo) & (t[k] < hi)]; roi(list(zip(q_.ret, q_.date)), f"{lab} {k} {lo}..{hi} won {q_.win.mean() if len(q_) else 0:.3f} said {q_.c.mean() if len(q_) else 0:.3f} market {q_.pm.mean() if len(q_) else 0:.3f}")
