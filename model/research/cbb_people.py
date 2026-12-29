"""Do college players' own ratings add to the live basketball rating (already with sat-out players and the books' earlier lines)?
All from earlier games only: shift = who has been playing lately against the season as a whole; back = regulars who missed much of the season and are playing again;
talent = the lineup's rating per 40 minutes, with last season's play counted for men with few minutes, against what the team's rating implies; depth = share of minutes by the top five; young = share of minutes by men with no games last season.
Fitted through 2024-25, judged on 2025-26 and 2026-27."""
import traceback
from collections import defaultdict
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot, ols
from research.past_lines import ratings
from research.college_study import nm
from models import college_rating as C
def main():
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str, "h": str, "a": str}, low_memory=False, usecols=["gid", "live", "live_t", "own"]); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2021, 2028)]).merge(w, on="gid", how="left").sort_values("start", kind="stable").reset_index(drop=True); fr = []
    for y in range(2021, 2028):
        b = pd.read_csv(D / f"cbb_players_{y}.csv.gz", dtype={"gid": str, "p": str, "t": str}); fr.append(b)
        if y == 2021: say("columns", list(b.columns))
    b = pd.concat(fr); mc = "min" if "min" in b else "minutes"; b = b[b[mc] > 0]; LG = float(b.v.sum() / b[mc].sum()); box = {k: list(zip(x.p, x[mc], x.v)) for k, x in b.groupby(["gid", "t"])}; say("average per 40", round(LG * 40, 2), "team games", len(box))
    prior = {}; hist = defaultdict(dict); order = defaultdict(list); season = None; F = {}
    for day, q in g.groupby("day", sort=True):
        s = q.season.iloc[0]
        if s != season:
            if season is not None: prior = {p: (v[2], v[1]) for t in hist for p, v in hist[t].items() if v[1] >= 100}
            hist, order, season = defaultdict(dict), defaultdict(list), s
        for t in set(q.h) | set(q.a):
            n = len(order[t])
            if n < 5: continue
            L = [box[(x, t)] for x in order[t][-3:]]; now = defaultdict(float)
            for k in L:
                tm = sum(m for _, m, _ in k)
                for p, m, _ in k: now[p] += m / tm / 3
            tot = sum(v[1] for v in hist[t].values()); f = defaultdict(float); top = sorted(now.values(), reverse=True)[:5]
            for p, (gp, m, v, last) in hist[t].items():
                pr = prior.get(p); k = min(pr[1], 400) * .4 if pr else 0.; r = (v + 150 * LG + (k * pr[0] / pr[1] if pr else 0.)) / (m + 150 + k) - LG; r0 = (v + 150 * LG) / (m + 150) - LG; f["shift"] += 200 * r * (now[p] - m / tot); f["talent"] += 200 * r * now[p]; f["raw"] += 200 * r0 * m / tot
                if gp / n < .75 and last == n - 1: f["back"] += (1 - gp / n) * m / gp * max(0., r + 3 / 40)
                f["young"] += now[p] * (pr is None)
            act = {p for p, m, _ in L[-1]}; na, ta = sum(now[p] for p in act), sum(hist[t][p][1] for p in act)      # only men who played last time, so nobody missing is counted again
            for p in act:
                gp, m, v, last = hist[t][p]; pr = prior.get(p); k = min(pr[1], 400) * .4 if pr else 0.; r = (v + 150 * LG + (k * pr[0] / pr[1] if pr else 0.)) / (m + 150 + k) - LG; f["role"] += 200 * r * (now[p] / na - m / ta)
            f["depth"] = sum(top); F[(day, t)] = dict(f)
        for r in q.itertuples():
            for t in (r.h, r.a):
                k = box.get((r.gid, t))
                if not k: continue
                i = len(order[t]); order[t].append(r.gid)
                for p, m, v in k: o = hist[t].get(p, (0, 0., 0., 0)); hist[t][p] = (o[0] + 1, o[1] + m, o[2] + v, i)
    c = ["shift", "role", "talent", "back"]
    for k in c: g[k] = [F.get((d, h), {}).get(k, 0. if (d, h) in F else np.nan) - F.get((d, a), {}).get(k, 0. if (d, a) in F else np.nan) for d, h, a in zip(g.day, g.h, g.a)]
    z = g[g.own.astype(str).eq("True") & g.live.notna()].dropna(subset=c).copy(); z["ym"] = z.hs - z.as_; z["e"] = z.ym - z.live
    Ln = pd.read_csv(D / "cbb_lines2.csv.gz"); Ln["start"] = pd.to_datetime(Ln.start, utc=True); z["hk"], z["ak"] = z.hn.map(nm), z.an.map(nm); j = z.merge(Ln[["hk", "ak", "start", "cs"]], on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid"); j["cm"] = -j.cs; j["date"] = j.day; j["d"] = j.cm - j.live; j = j.sort_values(["season", "start"], kind="stable"); r = np.concatenate([ratings(x.reset_index(drop=True), "d", 30, 1., -1, 0) for _, x in j.groupby("season", sort=True)]); j["f"] = j.live + .5 * np.nan_to_num(r); j["ef"] = j.ym - j.f; j["b"] = j.cm - j.f
    o, n = z[z.season <= 2025], z[z.season >= 2026]; jn = j[(j.season >= 2026) & j.cm.notna()]; jo = j[(j.season <= 2025) & j.cm.notna()]; say("games", len(o), len(n), "with lines", len(jo), len(jn))
    for S in [[k] for k in c] + [["role", "talent"], ["shift", "role"], ["role", "back"]]:
        bo, to = ols(o[S].values, o.e.values)[:2]; bn, tn = ols(n[S].values, n.e.values)[:2]; bl, tl = ols(jo[S].values, jo.b.values)[:2]; bj, tj = ols(jn[S].values, jn.ef.values)[:2]; v = jn[S].values @ bo[1:]; gain = jn.ef ** 2 - (jn.ef - v) ** 2; lo, hi = boot(gain.values, jn.date.values); v1 = n[S].values @ bo[1:]; g1 = n.e ** 2 - (n.e - v1) ** 2; l1, h1 = boot(g1.values, n.day.values)
        say(S, "old", np.round(bo[1:], 3), np.round(to[1:], 1), "new", np.round(bn[1:], 3), np.round(tn[1:], 1), f"| on live rating {g1.mean():+.3f} ({l1:+.3f} to {h1:+.3f}) | with past lines", np.round(bj[1:], 3), np.round(tj[1:], 1), f"{gain.mean():+.3f} ({lo:+.3f} to {hi:+.3f})", "books see it", np.round(tl[1:], 1), "miss", round(float(np.sqrt((jn.ef ** 2).mean())), 3), "->", round(float(np.sqrt(((jn.ef - v) ** 2).mean())), 3), "close", round(float(np.sqrt(((jn.ym - jn.cm) ** 2).mean())), 3), "avg size", round(float(np.abs(v).mean()), 2), "max", round(float(np.abs(v).max()), 1))
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
