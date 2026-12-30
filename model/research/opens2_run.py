"""Try to break it: real opening odds, no team that played yesterday, half a point given up, and an opener a book really offered."""
import traceback, json
import numpy as np, pandas as pd
from research.opens import *
from research.factor_lab import D
from research import early_lines as E
from backtest import historical_data as H
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a) if a == a and a else np.nan
def show(d, m, lab, slip=0.):
    q = d[m]; g = (q.us - q.op).values; over = g > 0; ln = q.op.values + np.where(over, slip, -slip); z = np.where(over, q.y - ln, ln - q.y); pr = np.where(over, [dec(x) for x in q.po], [dec(x) for x in q.pu]).astype(float); ok = np.isfinite(pr)
    r = np.where(z > 0, pr - 1, np.where(z < 0, -1., 0.)); r, z, dy = r[ok], z[ok], q.date.values[ok]
    if len(r) < 40: say(f"   {lab}: {len(r)} priced games, too few"); return
    lo, hi = boot(r, dy); say(f"   {lab}: {len(r)} games, won {(z > 0).sum() / (z != 0).sum():.1%}, average odds {np.nanmean(pr[ok]):.3f}, return {r.mean():+.1%} (90% {lo:+.1%} to {hi:+.1%})")
def total(s, cuts, half, shares, lim, gap):
    t = pd.read_csv(D / f"pastlines_{s}_total_ot.csv"); op = E.openers(s, set(t.date)); f = lambda k: pd.to_numeric(pd.Series([(op.get((r.date, r.a, r.h)) or ({}, {}))[0].get(k) for r in t.itertuples()]), errors="coerce").values
    d = ours(t.rename(columns=dict(ot="o", ct="c", yt="y")).assign(op=f("total"), po=f("over_odds"), pu=f("under_odds")), "total", half, shares); d = d.dropna(subset=["op"]); d = d[(d.op - d.c).abs() <= lim].reset_index(drop=True); x = context(d, gap); N = np.arange(len(d)) >= len(d) // 2; g = (d.us - d.op).abs().values; fresh = ((x.rh > 1) & (x.ra > 1)).values
    say(f"## {s.upper()} totals at the opener; odds known {d.po.notna().mean():.0%}, odds over {d.po.median()} under {d.pu.median()}, openers {d.op.value_counts().head(5).to_dict()}, closes {d.c.value_counts().head(5).to_dict()}")
    for c in cuts:
        for lab, q in (("older", ~N), ("newer", N)):
            show(d, q & (g >= c), f"gap {c}+ {lab}"); show(d, q & (g >= c) & fresh, f"gap {c}+ {lab}, nobody played yesterday"); show(d, q & (g >= c), f"gap {c}+ {lab}, {.5 if s != 'nhl' else .25} worse number", .5 if s != "nhl" else .25)
    for y, k in pd.Series(d.date.str[:7]).groupby(d.date.str[:7]):
        m = np.zeros(len(d), bool); m[k.index] = True; m &= g >= cuts[-1]
        if m.sum() >= 40: show(d, m, f"month {y}")
def cbb():
    from research.college_study import nm
    from models import college_rating as C
    j0 = json.load(open(D / "cbb_books.json")) if (D / "cbb_books.json").exists() else None; say("cbb books file", j0 is not None)
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False, usecols=["gid", "live_t", "own"]); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)])
    g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w, on="gid"); j = j[j.own.astype(str).eq("True")]
    d = ours(pd.DataFrame(dict(date=j.day, h=j.h, a=j.a, neutral=j.neutral, o=j.live_t, y=j.hs + j.as_, c=j.ct, op=j.ot, po=-110., pu=-110.)), "total", 30, (.5, .8)); d = d.dropna(subset=["op"]); d = d[(d.op - d.c).abs() <= 15].reset_index(drop=True); x = context(d, 90); N = np.arange(len(d)) >= len(d) // 2; gp = (d.us - d.op).abs().values; fresh = ((x.rh > 1) & (x.ra > 1)).values; n = np.minimum(x.nh, x.na).values
    say("## CBB totals at the opener, at -110")
    for c in (3, 4, 5):
        for lab, q in (("older", ~N), ("newer", N)):
            show(d, q & (gp >= c), f"gap {c}+ {lab}"); show(d, q & (gp >= c) & fresh, f"gap {c}+ {lab}, nobody played yesterday"); show(d, q & (gp >= c), f"gap {c}+ {lab}, half a point worse", .5); show(d, q & (gp >= c), f"gap {c}+ {lab}, a point worse", 1.); show(d, q & (gp >= c) & (n >= 5), f"gap {c}+ {lab}, after 5 games")
for f in (lambda: total("nba", (3, 4, 5), 15, (.5, .8), 12, 60), lambda: total("nhl", (.4, .5, .6), 15, (1., .5), 1.5, 60), lambda: total("mlb", (.6, .8), 15, (.5, .8), 2.5, 60), cbb):
    try: f()
    except Exception: say("ERROR", traceback.format_exc()[-1000:].replace("\n", " / "))
