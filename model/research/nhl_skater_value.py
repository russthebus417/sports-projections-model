"""What is a missing NHL skater worth? Box-score value (points and ice time) instead of on/off numbers.

Decided before looking: fitted on seasons 2018-19 to 2022-23, judged on 2023-24 onward. A player's value uses only earlier games this season (points shrunk
toward his position's average). A missing man counts by the share of the season he had played, because our season-long ratings already know the rest; men coming
back count the same way. Bar: smaller miss than no adjustment in 95% of reshuffles, same sign in both halves. Uses who really dressed, so it is a ceiling for live reports."""
import time, traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
from research.factor_lab import say, D
from research.factor_lab2 import boot
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
URL = "https://api.nhle.com/stats/rest/en/skater/summary"


def one(gid):
    for k in range(5):
        try:
            r = S.get(f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore", timeout=25)
            if r.status_code == 404: return None
            if r.status_code == 200:
                j = r.json(); out = []
                if j.get("gameState") not in ("OFF", "FINAL"): return []
                y = int(str(gid)[:4])
                for s, o in (("homeTeam", "awayTeam"), ("awayTeam", "homeTeam")):
                    b = (j.get("playerByGameStats") or {}).get(s) or {}
                    for q in ("forwards", "defense"):
                        for x in b.get(q) or []:
                            mm, ss = (x.get("toi") or "0:0").split(":"); out.append((y, j["gameDate"], gid, "H" if s == "homeTeam" else "R", j[s]["abbrev"], j[o]["abbrev"], x["playerId"], x["name"]["default"], "D" if q == "defense" else "F", x.get("goals") or 0, x.get("points") or 0, x.get("powerPlayGoals") or 0, x.get("sog") or 0, int(mm) * 60 + int(ss)))
                return out
        except Exception: pass
        time.sleep(1 + 2 * k)
    return []


def logs():
    p = D / "nhl_box.csv.gz"
    if p.exists(): return pd.read_csv(p)
    out = []; t0 = time.time()
    for y in range(2026, 2017, -1):
        top = {2020: 868, 2018: 1271, 2019: 1271, 2026: 640}.get(y, 1312)
        with ThreadPoolExecutor(16) as ex: got = list(ex.map(one, [y * 1000000 + 20000 + k for k in range(1, top + 1)]))
        out += [r for g in got if g for r in g]; say("season", y, "games", sum(bool(g) for g in got), "of", top, round(time.time() - t0), "s")
        if time.time() - t0 > 2300: break
    d = pd.DataFrame(out, columns=["season", "day", "gid", "side", "t", "opp", "pid", "name", "pos", "g", "p", "pp", "sh", "toi"]).drop_duplicates(["gid", "pid"]); d.to_csv(p, index=False); return d


def fit(X, y): X1 = np.c_[np.ones(len(X)), X]; A = np.linalg.pinv(X1.T @ X1); b = A @ X1.T @ y; e = y - X1 @ b; return b, b / np.sqrt(np.diag(A) * (e @ e) / (len(y) - X1.shape[1]))


def main():
    d = logs(); d["f"] = d.pos != "D"; say("rows", len(d), "a man's points a game", d.groupby("f").p.mean().round(2).to_dict(), "minutes", (d.groupby("f").toi.mean() / 60).round(1).to_dict())
    G = {k: v for k, v in d.groupby(["gid", "t"])}; g = d.groupby(["season", "day", "gid", "side"]).agg(t=("t", "first"), goals=("g", "sum")).unstack("side").dropna(); rows = []; rate = defaultdict(float); rt = defaultdict(float); hist = {}; now = None; lg = 3.0
    avg = {True: .50, False: .33}; base_t = {True: 15.5, False: 20.}
    for (season, day, gid), r in g.sort_index().iterrows():
        h, a = r[("t", "H")], r[("t", "R")]; m, tot = r[("goals", "H")] - r[("goals", "R")], r[("goals", "H")] + r[("goals", "R")]
        if season != now: now = season; hist = defaultdict(lambda: [0, {}]); rate = defaultdict(float, {k: .6 * v for k, v in rate.items()}); rt = defaultdict(float, {k: .6 * v for k, v in rt.items()})
        pm = rate[h] - rate[a] + .2; pt = lg * 2 + rt[h] + rt[a]; f = {}
        for s, t in (("h", h), ("a", a)):
            n, men = hist[t]; dressed = set(G[(gid, t)].pid)
            if n >= 12:
                x = defaultdict(float)
                for p, (gp, pts, toi, fw, pp, sh) in men.items():
                    if gp < 5: continue
                    part = gp / n; miss = part - (p in dressed); v = (pts + 15 * avg[fw]) / (gp + 15); k = "F" if fw else "D"; low = {True: .22, False: .17}[fw]
                    over = max(0., v - low); mins = toi / gp / 60 - {True: 11., False: 15.}[fw]
                    x["pts"] += miss * over; x["pts" + k] += miss * over; x["min"] += miss * max(0, mins) / 10; x["min" + k] += miss * max(0, mins) / 10
                    if miss > 0: x["out"] += miss * over; x["outmin"] += miss * max(0, mins) / 10
                    else: x["back"] += miss * over
                    x["sh"] += miss * max(0., (sh + 15 * (1.9 if fw else 1.3)) / (gp + 15) - (1.2 if fw else .9))
                f[s] = x
        if len(f) == 2:
            z = dict(gid=gid, season=season, day=day, m=float(np.clip(m, -5, 5)), pm=pm, t=tot, pt=pt)
            for c in ("pts", "ptsF", "ptsD", "min", "minF", "minD", "out", "outmin", "back", "sh"): z[c] = f["a"][c] - f["h"][c]; z["s" + c] = f["a"][c] + f["h"][c]
            rows.append(z)
        e = np.clip(m, -4, 4) - pm; rate[h] += .035 * e; rate[a] -= .035 * e; e = tot - pt; rt[h] += .02 * e; rt[a] += .02 * e; lg += .002 * (tot / 2 - lg)
        for t in (h, a):
            H = hist[t]; H[0] += 1
            for p, fw, pts, toi, pp, sh in G[(gid, t)][["pid", "f", "p", "toi", "pp", "sh"]].itertuples(index=False):
                o = H[1].get(p, (0, 0, 0, fw, 0, 0)); H[1][p] = (o[0] + 1, o[1] + pts, o[2] + toi, fw, o[4] + pp, o[5] + sh)
    z = pd.DataFrame(rows); z["e"] = z.m - z.pm; z["et"] = z.t - z.pt; o, n = z[z.season <= 2022], z[z.season >= 2023]; say("games", len(o), len(n), "base miss", round(float(z.e.abs().mean()), 3), "zero-rating miss", round(float((z.m - .2).abs().mean()), 3), "avg size of pts", round(float(z.pts.abs().mean()), 3))
    for y, p in (("e", ""), ("et", "s")):
        for c in (["pts"], ["min"], ["pts", "min"], ["ptsF", "ptsD"], ["minF", "minD"], ["out", "back"], ["outmin"], ["sh"], ["pts", "minD"]):
            X = [p + k for k in c]; b, t = fit(o[X].values, o[y].values); b2, t2 = fit(n[X].values, n[y].values); ba, ta = fit(z[X].values, z[y].values); g0 = n[y].values - b[0]; v = n[X].values @ b[1:]; gain = g0 ** 2 - (g0 - v) ** 2; lo, hi = boot(gain, n.day.values); L = np.abs(v) >= np.quantile(np.abs(v), .9)
            say(f"{'margin' if y == 'e' else 'total':6s} {'+'.join(c):12s} old {np.round(b[1:], 2)} (t {np.round(t[1:], 1)}) new {np.round(b2[1:], 2)} (t {np.round(t2[1:], 1)}) all {np.round(ba[1:], 2)} | unseen sq gain {gain.mean():+.4f} (95% {np.quantile([lo, hi], 0):+.4f} to {hi:+.4f}) biggest tenth miss {np.abs(g0[L]).mean():.3f} -> {np.abs((g0 - v)[L]).mean():.3f}, moved {np.abs(v[L]).mean():.2f}")
    for lab, X, w in (("min .14", ["outmin"], None), ("pts", ["out"], None), ("both, fitted", ["outmin", "out"], None), ("mix", ["mix"], None)):
        for q in (o, n, z): q["mix"] = .5 * (.14 * q.outmin + .27 * q.out)
        b, t = fit(o[X].values, o.e.values); b2, t2 = fit(n[X].values, n.e.values); g0 = n.e.values - b[0]; v = n[X].values @ b[1:]; gain = g0 ** 2 - (g0 - v) ** 2; lo, hi = boot(gain, n.day.values); L = np.abs(v) >= .3
        say(f"PICK {lab:12s} old {np.round(b[1:], 2)} ({np.round(t[1:], 1)}) new {np.round(b2[1:], 2)} ({np.round(t2[1:], 1)}) gain {gain.mean():+.4f} (90% {lo:+.4f} to {hi:+.4f}) seasons {[round(float(x), 3) for x in pd.Series(gain).groupby(n.season.values).mean()]} | moved .3+ goals: n={L.sum()} miss {np.abs(g0[L]).mean():.3f} -> {np.abs((g0 - v)[L]).mean():.3f}")
    b, t = fit(o[["sout"]].values, o.et.values); b2, t2 = fit(n[["sout"]].values, n.et.values); g0 = n.et.values - b[0]; v = n[["sout"]].values @ b[1:]; gain = g0 ** 2 - (g0 - v) ** 2; lo, hi = boot(gain, n.day.values); say("PICK total, out points", np.round(b[1:], 2), np.round(t[1:], 1), np.round(b2[1:], 2), np.round(t2[1:], 1), f"gain {gain.mean():+.4f} ({lo:+.4f} to {hi:+.4f}) average {z.sout.mean():.3f}")
    last = z[z.season == 2026]; say("this season", len(last), np.round(fit(last[["pts"]].values, last.e.values)[0][1:], 2))


try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
