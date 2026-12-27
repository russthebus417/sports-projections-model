"""Small-weight factors and weather on the full live MLB total (last seasons' carry-over, starters, park, calibration, weather, Elo half).

Rules set before looking.
 A. The rejected factors, all together at 25% weight, fitted on 2022-24: used only if at least 90% sure on unseen 2025-26 games and better in most seasons left out.
 B. Weather counted in full in both halves of the total instead of only the pitcher/team half: used only if at least 90% sure over all seasons, on 2025-26 alone, and better in most seasons.
Not replayed: platoon splits and bullpen fatigue. Weather is what the park reported, not a forecast."""
import math, re
import numpy as np, pandas as pd
import config
from backtest import historical_data as H
from data import mlb as api
from models.adjustments import mlb_weather_and_park_delta as wx
from models.distributions import load_quant_defaults, mlb_game_distribution as dist, shrinkage, total_shift
from models.elo import EloRatingEngine
from research import factor_lab as L
from research.factor_lab import say, fit
from research.full_model_study import pitcher_logs
got = {}; real = L.walk
def walk(sport, g, where, off, k, extra=None, **kw):
    got["d"] = real(sport, g, where, off, k, lambda r, dt: {**extra(r, dt), "pk": str(r.pk), "T": r.temp, "W": r.wind, "sky": r.sky}, **kw); return got["d"]
L.walk = walk; L.judge = lambda *a, **k: None; L.mlb(); f = got["d"]
W0, W1 = .508375, .491625; KP = load_quant_defaults()["weighting"]["shrinkage_k"]["MLB_team"]["k"]; WC = load_quant_defaults()["weather"]["MLB"]
df = H.load_multiseason_mlb((2021, 2022, 2023, 2024, 2025, 2026)); logs = {}
for y in range(2021, 2027):
    x = df[df.season == y]; logs[y] = pitcher_logs({int(i) for c in ("home_pitcher_id", "away_pitcher_id") for i in x[c].dropna()}, y); say("pitchers", y, len(logs[y]))
def fip(pid, y, d):
    if pid is None or pd.isna(pid): return 4.10
    t = np.zeros(4)
    for yr, w in ((y, 1.), (y - 1, .5)):
        for x in logs.get(yr, {}).get(str(int(pid)), []):
            if x[0] < d: t += w * np.array(x[1:])
    ip, hr, bb, k = t; return (ip * api.compute_fip(hr, bb, 0, k, ip) + 60 * 4.10) / (ip + 60)
S, old_, elo, season, rows = {}, {}, None, None, []
def team(t, i):
    s = S.get(t, [0, 0, 0]); n, v = s[2], s[i]
    if t in old_: n += old_[t][2] / 3; v += old_[t][i] / 3
    return shrinkage(v / n if n else 4.45, n * 38., 4.45, KP)
clip = lambda x: max(1.8, min(9.5, x))
for r in df.to_dict("records"):
    d, h, a, y = r["game_date"], r["home_abbr"], r["away_abbr"], r["season"]; hs, as_ = float(r["home_score"]), float(r["away_score"])
    if y != season: old_, S, season, elo = S, {}, y, EloRatingEngine("mlb")          # the live Elo half uses this season only
    if y >= 2022 and S.get(h, [0] * 3)[2] >= 10 and S.get(a, [0] * 3)[2] >= 10:
        pf = config.MLB_PARK_FACTORS.get(h, (1., 0))[0]; e = config.SPORTS["mlb"].home_adv_pts / 2
        hp = .6 * fip(r["home_pitcher_id"], y, d) / 4.10 * 4.45 + .4 * team(h, 1); ap = .6 * fip(r["away_pitcher_id"], y, d) / 4.10 * 4.45 + .4 * team(a, 1)
        mh, ma = team(h, 0) * ap / 4.45 * pf + e, team(a, 0) * hp / 4.45 * pf - e; s = total_shift("mlb", dist(clip(mh), clip(ma))["mean_total"])
        rows.append(dict(pk=str(r["game_id"]), home=h, y=hs + as_, main=dist(clip(mh + s), clip(ma + s))["mean_total"], elo=elo.predict(h, a, park_factor=pf)["proj_total"]))
    elo.update(h, a, hs, as_)
    for t, x, z in ((h, hs, as_), (a, as_, hs)): q = S.setdefault(t, [0., 0., 0]); q[0] += x; q[1] += z; q[2] += 1
m = f.merge(pd.DataFrame(rows), on="pk"); roof = {t: str((v or {}).get("roof") if isinstance(v, dict) else v) for t, v in config.MLB_STADIUMS.items()}; say("roofs", {t: next((x for x in ("dome", "retractable") if x in v), "open") for t, v in roof.items() if "dome" in v or "retract" in v})
SPOT = {"CF": 1., "LF": .71, "RF": .71}
def weather(q):
    if "dome" in roof.get(q.home, "") or "retract" in roof.get(q.home, "") or "Dome" in str(q.sky) or "Closed" in str(q.sky): return 0., 0.
    t = (float(q["T"]) - WC["temp_ref_f"]) * WC["b_temp_per_f"] if str(q["T"]).isdigit() else 0.; s = str(q.W); mph = float((re.match(r"(\d+)", s) or [0, 0])[1]); c = SPOT.get(s[-2:], 0.) * (1 if "Out" in s else -1 if "In From" in s else 0) * mph
    return t, math.copysign(max(0., abs(c) - WC["wind_threshold_mph"]), c) * WC["b_wind_out_per_mph"]
w = np.array([weather(q) for _, q in m.iterrows()]); m["w_temp"], m["w_wind"] = w.T; m["w"] = np.clip(w.sum(1), -2.5, 2.5)
m["now"] = W0 * (m.main + m.w) + W1 * m.elo; m["left"] = m.y - m.now; m = m.dropna(subset=["left"]).reset_index(drop=True)
say("games", len(m), m.groupby("season").size().to_dict(), "| live rmse", m.groupby("season").left.apply(lambda x: round(float(np.sqrt((x ** 2).mean())), 3)).to_dict(), "| bias", m.groupby("season").left.mean().round(2).to_dict(), "| weather moves", round(float(m.w.abs().mean()), 2))
def sure(new, g):
    u, ix = np.unique(new.day.astype(str).values, return_inverse=True); R = np.random.default_rng(1).integers(0, len(u), (4000, len(u))); s, n = np.bincount(ix, g), np.bincount(ix); return ((s[R].sum(1) / n[R].sum(1)) > 0).mean()
def report(lab, new, move, c, ws):
    y = new.left.values - c; o = []
    for q in ws: g = y ** 2 - (y - q * move) ** 2; o.append(f"{q:.0%}: {100 * g.mean() / np.mean(y ** 2):+.3f}% ({sure(new, g):.0%} sure, moves {q * np.abs(move).mean():.2f})")
    say(f"{lab} n={len(new)} | " + " | ".join(o))
def slopes(lab, z, cols):
    X = np.c_[np.ones(len(z)), z[cols].values.astype(float)]; A = np.linalg.inv(X.T @ X); b = A @ X.T @ z.left.values; e = z.left.values - X @ b; s = np.sqrt(np.diag(A) * (e @ e) / (len(z) - X.shape[1])); say(lab, " ".join(f"{c} {x:+.2f} t={x / v:+.1f}" for c, x, v in zip(cols, b[1:], s[1:])))
old, new = m[m.season < 2025], m[m.season >= 2025]
say("--- B. weather in both halves"); mv = lambda z: W1 * z.w.values
report("B all seasons", m, mv(m), m.left.mean(), (.5, 1.)); report("B 2025-26", new, mv(new), old.left.mean(), (.5, 1.))
for s in sorted(m.season.unique()): z = m[m.season == s]; report(f"  B season {s}", z, mv(z), z.left.mean(), (1.,))
for lab, z in (("old", old), ("new", new)): slopes(f"leftover per run of our weather change ({lab}; 0 = right now is right, {W1:.2f} = full in both halves is right)", z, ["w_temp", "w_wind"])
for name, fix in (("on today's total", 0.), ("on the total with weather in both halves", 1.)):
    k = m.copy(); k["left"] = m.left - fix * mv(m); old, new = k[k.season < 2025], k[k.season >= 2025]
    X = [c for c in ["ref_total", "day_game", "after_night_h", "after_night_a", "opener", "getaway", "turf", "summer", "september", "miles_sum", "a_east", "busy_sum"] if k[c].std() > 1e-9]
    shift = lambda o, z, c: fit(o[c].values.astype(float), o.left.values, 20.)(z[c].values.astype(float)) - o.left.mean()
    say("--- A. small factors", name); report("A unseen 2025-26", new, shift(old, new, X), old.left.mean(), (.1, .25, .5, 1.))
    for s in sorted(k.season.unique()): z = k[k.season == s]; o = k[k.season != s]; report(f"  A season {s} left out", z, shift(o, z, X), z.left.mean(), (.25, 1.))
    for c in X:
        t = lambda q: float(np.corrcoef(q[c], q.left)[0, 1] * np.sqrt(len(q))); say(f"  {c:14s} old t={t(old):+.1f} new t={t(new):+.1f}")
