"""College basketball spreads: rate how far the books' earlier lines sat from OUR number for those games, and move part of the way."""
import traceback, numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.past_lines import ratings
from research.college_study import nm
from models import college_rating as C
def main():
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str, "h": str, "a": str}, low_memory=False); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True)
    g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)]); g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid")
    j = j.merge(w[["gid", "live", "live_t", "own"]], on="gid"); j = j[j.own.astype(str).eq("True")]; j["date"] = j.day; j["cm"] = -j.cs; j["ym"], j["yt"] = j.hs - j.as_, j.hs + j.as_; j = j.sort_values("start").reset_index(drop=True)
    for nme, c, o, y, sign in (("margin", "cm", "live", "ym", -1), ("total", "ct", "live_t", "yt", 1)):
        j["d"] = j[c] - j[o]
        for half in (15, 30, 60):
            for lam in (1., 3.):
                r = np.concatenate([ratings(q.reset_index(drop=True), "d", half, lam, sign, 0) for _, q in j.groupby("season", sort=True)]); q = j.sort_values("season", kind="stable").assign(r=r).dropna(subset=["r", c, o])
                for s in (.35, .5, .7):
                    f = q[o] + s * q.r; gain = (q[y] - q[o]) ** 2 - (q[y] - f) ** 2; lo, hi = boot(gain.values, q.date.values)
                    say(nme, "half", half, "pull", lam, "share", s, "n", len(q), "miss", round(float(np.sqrt(((q[y] - q[o]) ** 2).mean())), 3), "->", round(float(np.sqrt(((q[y] - f) ** 2).mean())), 3), "close", round(float(np.sqrt(((q[y] - q[c]) ** 2).mean())), 3), f"gain {gain.mean():+.3f} ({lo:+.3f} to {hi:+.3f})", gain.groupby(q.season).mean().round(2).to_dict())
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
