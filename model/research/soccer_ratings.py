"""Attack and defence ratings solved from every earlier match at once, on goals, xG or a mix. Research only.
Settings are picked on the older season and judged on the newer one, which they never saw. The closing odds are the benchmark."""
from __future__ import annotations
import difflib, io, itertools, json
import numpy as np, pandas as pd, requests
from research.extended_sports_audit import probability_metrics
from research.asa_mls import replay
from soccer import LEAGUES, score_matrix

GRID = [dict(half=h, mix=m, ridge=r) for h, m, r in itertools.product((90, 180, 365), (0., .5, .7, .85, 1.), (4., 8., 16.))]
CSV = {"EPL": "E0", "La Liga": "SP1", "Serie A": "I1", "Bundesliga": "D1", "Ligue 1": "F1"}
MIN_GAMES = 5


def fit(h, a, yh, ya, w, n, ridge, prior_home=.2):
    """Poisson fit of log goals = level + home edge + attack - defence. Returns a function giving expected goals."""
    x = np.zeros(2 * n + 2); x[-2] = np.log(max(.5, np.average((yh + ya) / 2, weights=w))) - prior_home / 2; x[-1] = prior_home; x0 = x.copy(); m = len(h); i = np.arange(m)
    X = np.zeros((2 * m, 2 * n + 2)); X[i, h] = 1; X[i, n + a] = -1; X[i, -1] = 1; X[m + i, a] = 1; X[m + i, n + h] = -1; X[:, -2] = 1; y, W = np.r_[yh, ya], np.r_[w, w]; pen = np.full(2 * n + 2, ridge); pen[-2] = .01; pen[-1] = 10.
    for _ in range(6):
        mu = np.exp(np.clip(X @ x, -3, 2)); x = x + np.linalg.solve((X * (W * mu)[:, None]).T @ X + np.diag(pen), X.T @ (W * (y - mu)) - pen * (x - x0))
    return lambda p, q: (np.exp(x[-2] + x[-1] + x[p] - x[n + q]), np.exp(x[-2] + x[q] - x[n + p]))


def walk(d, half, mix, ridge):
    d = d.reset_index(drop=True); T = {t: i for i, t in enumerate(sorted(set(d.home_team_id) | set(d.away_team_id)))}; h, a = d.home_team_id.map(T).values, d.away_team_id.map(T).values
    day = pd.to_datetime(d.day).values.astype("datetime64[D]").astype(int); out = np.full((len(d), 2), np.nan); s = [d.home_score.values.astype(float), d.away_score.values.astype(float)]
    xg = [d.home_team_xgoals.values.astype(float), d.away_team_xgoals.values.astype(float)]; ok = d.xg_valid.values.astype(bool); y = [np.where(ok, mix * np.nan_to_num(x) + (1 - mix) * g, g) for x, g in zip(xg, s)]
    for t in np.unique(day):
        past = day < t; now = day == t
        if past.sum() < 30: continue
        lh, la = fit(h[past], a[past], y[0][past], y[1][past], .5 ** ((t - day[past]) / half), len(T), ridge)(h[now], a[now]); out[now, 0], out[now, 1] = np.clip(lh, .3, 4), np.clip(la, .25, 4)
    seen = np.zeros(len(T), int); n = np.zeros(len(d), int)
    for t in np.unique(day):
        k = np.flatnonzero(day == t); n[k] = np.minimum(seen[h[k]], seen[a[k]])
        for i in k: seen[h[i]] += 1; seen[a[i]] += 1
    out[n < MIN_GAMES] = np.nan; return out


def probs(lh, la):
    g = np.asarray(score_matrix(float(lh), float(la))); return [float(np.tril(g, -1).sum()), float(np.trace(g)), float(np.triu(g, 1).sum())]


def closing_odds(code):
    """Average closing 1X2 odds with the margin removed, from football-data.co.uk."""
    if code not in CSV: return None
    out = []
    for s in ("2526", "2627"):
        try:
            r = requests.get(f"https://www.football-data.co.uk/mmz4281/{s}/{CSV[code]}.csv", timeout=30); r.raise_for_status(); c = pd.read_csv(io.BytesIO(r.content), encoding="latin-1"); q = 1 / c[["AvgCH", "AvgCD", "AvgCA"]].apply(pd.to_numeric, errors="coerce")
            out.append(pd.DataFrame({"day": pd.to_datetime(c["Date"], dayfirst=True).dt.date, "h": c["HomeTeam"], "a": c["AwayTeam"], "hs": c["FTHG"], "as_": c["FTAG"], "p": q.div(q.sum(axis=1), axis=0).values.tolist()}).dropna())
        except Exception as e: print("odds", code, s, type(e).__name__)
    return pd.concat(out) if out else None


def attach(d, o):
    """Closing chances per match, by date, score and team names."""
    if o is None or "home_name" not in d: return [None] * len(d)
    near = lambda x, y: difflib.SequenceMatcher(None, str(x).lower(), str(y).lower()).ratio() + (.4 if str(x).lower() in str(y).lower() or str(y).lower() in str(x).lower() else 0); res = []
    for r in d.itertuples():
        c = o[(o.day.map(lambda x: abs((x - r.day).days)) <= 1) & (o.hs == r.home_score) & (o.as_ == r.away_score)]; s = [(near(q.h, r.home_name) + near(q.a, r.away_name), q.p) for q in c.itertuples()]
        res.append(max(s, key=lambda z: z[0])[1] if s and max(s, key=lambda z: z[0])[0] > .9 and np.isfinite(max(s, key=lambda z: z[0])[1]).all() else None)
    return res


def gain(y, p, q, day):
    e = ((p - y) ** 2).sum(1) - ((q - y) ** 2).sum(1); d = pd.DataFrame({"d": day, "e": e}).groupby("d").e.agg(["sum", "size"]).values; s = d[np.random.default_rng(0).integers(0, len(d), (2000, len(d)))].sum(1); lo, hi = np.percentile(s[:, 0] / s[:, 1], [5, 95]); return [round(float(v), 5) for v in (e.mean(), lo, hi)]


def run(frames, grid=GRID, odds=closing_odds):
    F = {}
    for code, d in frames.items():
        d = d.sort_values(["day", "game_id"]).reset_index(drop=True); live = {r["game_id"]: r["baseline"] for r in replay(d, None, code=code)}; d["live"] = d.game_id.map(live); d["code"] = code; d["old"] = d.season_name != d.season_name.max(); d["close"] = attach(d, odds(code)); F[code] = d
    A = pd.concat(F.values(), ignore_index=True); y = np.eye(3)[np.where(A.home_score > A.away_score, 0, np.where(A.home_score < A.away_score, 2, 1))]; best = {}; P = {}
    for g in grid:
        L = np.vstack([walk(d, **g) for d in F.values()]); q = np.array([probs(*v) if np.isfinite(v).all() else [np.nan] * 3 for v in L]); P[json.dumps(g)] = (q, L); k = A.old.values & np.isfinite(q[:, 0]) & A.live.notna().values
        b = float(((q[k] - y[k]) ** 2).sum(1).mean()); best.setdefault("goals" if g["mix"] == 0 else "xg", []).append((b, json.dumps(g)))
    pick = {n: min(v) for n, v in best.items()}; out = {"picked_on_last_season": pick, "tests": {}}
    if "xg" not in pick: pick["xg"] = pick["goals"]
    new, plain = P[pick["xg"][1]][0], P[pick.get("goals", pick["xg"])[1]][0]; live = np.array([v if isinstance(v, list) else [np.nan] * 3 for v in A.live]); close = np.array([v if isinstance(v, list) else [np.nan] * 3 for v in A.close]); half = (new + live) / 2; ok = np.isfinite(new[:, 0]) & np.isfinite(live[:, 0])
    L = P[pick["xg"][1]][1]
    def table(k):
        if k.sum() < 10: return {"n": int(k.sum())}
        b = lambda q, k: round(float(((q[k] - y[k]) ** 2).sum(1).mean()), 5); D = A.day.values; r = {"n": int(k.sum()), "live": b(live, k), "goals_only": b(plain, k), "new": b(new, k), "new_and_live": b(half, k), "new_vs_live": gain(y[k], live[k], new[k], D[k]), "xg_vs_goals": gain(y[k], plain[k], new[k], D[k]),
             "goals_per_match": [round(float(L[k].sum(1).mean()), 2), round(float((A.home_score + A.away_score)[k].mean()), 2)]}
        c = k & np.isfinite(close[:, 0])
        if c.sum() >= 30: r["against_closing_odds"] = {"n": int(c.sum()), "live": b(live, c), "new": b(new, c), "close": b(close, c), "new_vs_close": gain(y[c], close[c], new[c], D[c]), "tenth_new": b(.9 * close + .1 * new, c), "quarter_new": b(.75 * close + .25 * new, c)}
        return r
    out["tests"]["last_season"] = table(ok & A.old.values); out["tests"]["this_season"] = table(ok & ~A.old.values)
    for code in F: out["tests"][code + " this season"] = table(ok & ~A.old.values & (A.code == code).values)
    for k, v in out["tests"].items(): print("RATINGS", k, json.dumps(v), flush=True)
    print("RATINGS picked", json.dumps(pick)); return out
