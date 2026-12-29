"""Do the closing lines of a team's EARLIER games make our number better? Never uses the line of the game being forecast.
Decided before looking: half-lives and pulls tried on the earlier half of games only; the blend is fitted there; judged once on the later half.
Bar: a smaller miss in 95% of reshuffles of the later half, with the same sign of weight in both."""
import traceback, sys, json
import numpy as np, pandas as pd
from research.factor_lab import say
from research.factor_lab2 import boot
from research import early_lines as E
from backtest import runner_v25 as R, historical_data as H
logit = lambda p: np.log(p / (1 - p)); sg = lambda x: 1 / (1 + np.exp(-x))
def ratings(d, col, half, lam, sign, drop):
    """What each team's earlier lines say about this game. sign -1: margins, +1: totals. drop: gap in days that starts a new season."""
    T = {t: i for i, t in enumerate(sorted(set(d.h) | set(d.a)))}; n = len(T); h, a = d.h.map(T).values, d.a.map(T).values; y = d[col].values.astype(float); t = pd.to_datetime(d.date).values.astype("datetime64[D]").astype(int); out = np.full(len(d), np.nan); ok = np.isfinite(y)
    for day in np.unique(t):
        now = t == day; q = ok & (t < day) & (t > day - 400)
        if q.sum() < 60: continue
        w = .5 ** ((day - t[q]) / half); hh, aa, yy = h[q], a[q], y[q]; mu = np.average(yy, weights=w); M = np.zeros((n, n)); np.add.at(M, (hh, hh), w); np.add.at(M, (aa, aa), w); np.add.at(M, (hh, aa), sign * w); np.add.at(M, (aa, hh), sign * w); r = w * (yy - mu)
        s = np.linalg.solve(M + np.eye(n) * lam, np.bincount(hh, r, n) + sign * np.bincount(aa, r, n)); out[now] = mu + s[h[now]] + sign * s[a[now]]
    return out
def study(sport):
    cap = {}; keep = R._run_challengers_for_sport; R._run_challengers_for_sport = lambda s, rows, **k: cap.__setitem__(s, rows) or {}
    getattr(R, f"run_{sport}_v25")(); R._run_challengers_for_sport = keep; df = getattr(H, f"load_multiseason_{sport}")(); hc, ac = ("abbr_home", "abbr_away") if "abbr_home" in df else ("home_abbr", "away_abbr") if "home_abbr" in df else ("home_team", "away_team")
    gid = next(c for c in ("game_id", "GAME_ID", "id", "game_pk") if c in df); who = {str(x[0]): (str(x[1]), str(x[2])) for x in df[[gid, ac, hc]].itertuples(index=False)}; rows = [r for r in cap[sport] if not (sport == "nfl" and r["date"] >= E.NFL_FORWARD)]
    op = E.openers(sport, {r["date"] for r in rows if r["date"] >= "2021-07-01"}) if sport != "nfl" else {}; L = []
    for r in rows:
        a, h = who.get(str(r["game_id"]), ("", "")); c = (op.get((r["date"], a, h)) or (None, None))[1] or r.get("odds") or {}; p = E.fair(c, "ml_home", "ml_away")
        L.append(dict(date=r["date"], h=h, a=a, ym=r["act_margin"], yt=r["act_total"], om=r.get("bm"), ot=r.get("bt"), op=logit(np.clip(r["p_ml"], .02, .98)) if r.get("p_ml") else np.nan, cm=-c["spread_home"] if c.get("spread_home") is not None else np.nan, ct=c.get("total") or np.nan, cp=logit(p) if p else np.nan))
    d = pd.DataFrame(L).sort_values("date").reset_index(drop=True); d["yw"] = (d.ym > 0) * 1.; say(sport, "games", len(d), d.date.min(), d.date.max(), "lines", int(d.cm.notna().sum()), int(d.ct.notna().sum()), int(d.cp.notna().sum()))
    for nm, y, o, c, sign in (("margin", "ym", "om", "cm", -1), ("total", "yt", "ot", "ct", 1), ("win", "yw", "op", "cp", -1)):
        if (nm == "margin") == (sport in ("nhl", "mlb")) and nm != "total": continue
        if d[c].notna().sum() < 300 or d[o].notna().sum() < 300: say(sport, nm, "too few"); continue
        best = None; loss = (lambda q, f: (q[y] - f) ** 2) if nm != "win" else (lambda q, f: -(q[y] * np.log(sg(f)) + (1 - q[y]) * np.log(1 - sg(f))))
        for half in (10, 21, 45, 120):
            for lam in (.2, 1.):
                d["r"] = ratings(d, c, half, lam, sign, 60); q = d.dropna(subset=["r", o, c, y]); cut = q.date.iloc[len(q) // 2]; e, l = q[q.date < cut], q[q.date >= cut]; near = float(((e.r - e[c]) ** 2).mean())
                if best is None or near < best[0]: best = (near, half, lam, e.copy(), l.copy(), cut)
        near, half, lam, e, l, cut = best; X = lambda q, C: np.c_[np.ones(len(q)), q[C].values]
        if nm == "win":
            def fit(q, C):
                b = np.zeros(len(C) + 1); Z = X(q, C)
                for _ in range(40): p = sg(Z @ b); b += np.linalg.solve((Z * (p * (1 - p))[:, None]).T @ Z + np.eye(len(b)) * 1e-6, Z.T @ (q[y].values - p))
                return b
        else: fit = lambda q, C: np.linalg.lstsq(X(q, C), q[y].values, rcond=None)[0]
        b0, b1, b2 = fit(e, [o]), fit(e, [o, "r"]), fit(l, [o, "r"]); f0, f1 = X(l, [o]) @ b0, X(l, [o, "r"]) @ b1; g = loss(l, f0) - loss(l, f1); lo, hi = boot(g.values, l.date.values); m = lambda f: round(float(np.sqrt(loss(l, f).mean())) if nm != "win" else float(loss(l, f).mean()), 4)
        ll = l.assign(f=f1); bc = fit(l, [c, "r"]); bo = fit(l, [c, "f"] if False else [c, o]) if nm != "win" else fit(l, [c, o])
        say(sport, nm, "half", half, "pull", lam, "| judged", len(l), "from", cut, "| ours", m(l[o].values), "rescaled", m(f0), "with past lines", m(f1), "past lines alone", m(l.r.values), "close", m(l[c].values), "| weights old", np.round(b1, 2), "new", np.round(b2, 2), f"| gain {g.mean():+.4f} (90% {lo:+.4f} to {hi:+.4f})", "by year", g.groupby(l.date.str[:4]).mean().round(3).to_dict())
if __name__ == "__main__":
  for s in ("nfl", "nba", "nhl", "mlb"):
      try: study(s)
      except Exception: say(s, "ERROR", traceback.format_exc()[-900:].replace("\n", " / "))
