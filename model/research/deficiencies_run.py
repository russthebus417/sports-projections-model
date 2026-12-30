"""Runs deficiencies.py on the saved replays of the pro leagues and college basketball."""
import traceback, glob, json
import numpy as np, pandas as pd
from research.deficiencies import audit, say
from research.factor_lab import D
say("files", [str(x).split("/")[-1] for x in glob.glob(str(D / "*"))])
def rd(n): return pd.read_csv(D / n)
def pro(s, half, gap, long):
    t = None
    for f in glob.glob(str(D / f"pastlines_{s}_*.csv")): say(f.split("/")[-1], list(pd.read_csv(f, nrows=2).columns))
    if s in ("nba", "nfl"):
        m = rd(f"pastlines_{s}_margin_om.csv"); audit(s.upper() + " margin", m.rename(columns=dict(om="o", cm="c", ym="y")), "margin", gap, half, long)
        t = rd(f"pastlines_{s}_total_ot.csv").merge(m[["date", "h", "a", "om"]], on=["date", "h", "a"], how="left"); audit(s.upper() + " total", t.rename(columns=dict(ot="o", ct="c", yt="y")), "total", gap, half, long)
    else:
        m = rd(f"pastlines_{s}_win_o50.csv"); audit(s.upper() + " winner (log odds)", m.rename(columns=dict(o50="o", cw="c", yw="y")), "margin", gap, half, long, True)
        t = rd(f"pastlines_{s}_total_ot.csv").merge(m[["date", "h", "a", "o50"]].rename(columns=dict(o50="om")), on=["date", "h", "a"], how="left"); audit(s.upper() + " total", t.rename(columns=dict(ot="o", ct="c", yt="y")), "total", gap, half, long)
def cbb():
    from research.college_study import nm
    from models import college_rating as C
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False, usecols=["gid", "live", "live_t", "own"]); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)])
    g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w, on="gid"); j = j[j.own.astype(str).eq("True")]
    b = pd.DataFrame(dict(date=j.day, h=j.h, a=j.a, neutral=j.neutral)); audit("CBB margin", b.assign(o=j.live, y=j.hs - j.as_, c=-j.cs), "margin", 90, 30, 22); audit("CBB total", b.assign(o=j.live_t, y=j.hs + j.as_, c=j.ct, om=j.live), "total", 90, 30, 22)
for f in (cbb, lambda: pro("nba", 15, 60, 50), lambda: pro("nhl", 15, 60, 50), lambda: pro("mlb", 15, 60, 100), lambda: pro("nfl", 30, 100, 10)):
    try: f()
    except Exception: say("ERROR", traceback.format_exc()[-1200:].replace("\n", " / "))
