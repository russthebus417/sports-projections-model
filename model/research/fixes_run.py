import traceback
import numpy as np, pandas as pd
from research.fixes import *
from research.factor_lab import D
rd = lambda n: pd.read_csv(D / n)
def cbb():
    from research.college_study import nm
    from models import college_rating as C
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False); say(list(w.columns)); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)])
    g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w[["gid", "live", "live_t", "own"]], on="gid"); j = j[j.own.astype(str).eq("True")]; b = pd.DataFrame(dict(date=j.day, h=j.h, a=j.a, neutral=j.neutral))
    def mf(d, x, l):
        hs = 1 - d.neutral.values; mo = pd.to_datetime(d.date).dt.month.values; return {"big favorites past 12": big(l, 12), "big favorites past 18": big(l, 18), "home, rematch": hs * x.again.values, "home, Jan on": hs * (mo < 9), "home, Feb on": hs * ((mo >= 2) & (mo < 9)), "played yesterday": b2b(x, "h") - b2b(x, "a")}
    def tf(d, x, l):
        mo = pd.to_datetime(d.date).dt.month.values; return {"neutral": d.neutral.values, "any team played yesterday": b2b(x, "h") + b2b(x, "a"), "rematch": x.again.values, "Jan on": (mo < 9) * 1., "Mar on": ((mo >= 3) & (mo < 9)) * 1.}
    study("CBB margin", b.assign(o=j.live, y=j.hs - j.as_, c=-j.cs), "margin", 30, 90, mf); study("CBB total", b.assign(o=j.live_t, y=j.hs + j.as_, c=j.ct), "total", 30, 90, tf)
def nhl():
    f = lambda d, x, l: {"played yesterday": b2b(x, "h") - b2b(x, "a"), "home played yesterday": b2b(x, "h"), "away played yesterday": -b2b(x, "a"), "played yesterday, other side rested": (b2b(x, "h") * (x.ra > 1)) - (b2b(x, "a") * (x.rh > 1)), "4+ days off": ((x.rh > 3) & (x.rh < 60)) * 1. - ((x.ra > 3) & (x.ra < 60)) * 1., "home": np.ones(len(d))}
    study("NHL winner", rd("pastlines_nhl_win_o50.csv").rename(columns=dict(o50="o", cw="c", yw="y")), "margin", 15, 60, f, True, 1.2)
    study("NHL total", rd("pastlines_nhl_total_ot.csv").rename(columns=dict(ot="o", ct="c", yt="y")), "total", 15, 60, lambda d, x, l: {"played yesterday": b2b(x, "h") + b2b(x, "a"), "level": np.ones(len(d))})
def mlb():
    study("MLB winner", rd("pastlines_mlb_win_o50.csv").rename(columns=dict(o50="o", cw="c", yw="y")), "margin", 15, 60, lambda d, x, l: {"home": np.ones(len(d)), "size": l, "day off": ((x.rh > 1) & (x.rh < 60)) * 1. - ((x.ra > 1) & (x.ra < 60)) * 1.}, True, 1.15)
    study("MLB total", rd("pastlines_mlb_total_ot.csv").rename(columns=dict(ot="o", ct="c", yt="y")), "total", 15, 60, lambda d, x, l: {"level": np.ones(len(d))})
for f in (cbb, nhl, mlb):
    try: f()
    except Exception: say("ERROR", traceback.format_exc()[-1200:].replace("\n", " / "))
