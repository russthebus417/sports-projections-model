"""Past lines in college basketball, on top of the live rating (cbb_walk 'live' / the fuller model replayed by cbb_live). Same fixed-share test."""
import traceback
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.past_lines2 import shares
from research.college_study import lines, nm, M
def main():
    say("files", sorted(p.name + " " + str(p.stat().st_size // 1000) + "k" for p in D.glob("*") if "c" in p.name)[:60])
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str, "h": str, "a": str}, low_memory=False); say("walk", list(w.columns)[:60], len(w))
    f = D / "cbb_lines2.csv.gz"
    if not f.exists():
        urls = [f"{M.BASE}/ncaab?bookIds={M.REQUEST_IDS}&period=game&division=D1&date={d:%Y%m%d}" for a, b in (("2023-11-06", "2024-04-08"), ("2024-11-04", "2025-04-08"), ("2025-11-03", "2026-04-07"), ("2026-11-02", "2026-12-28")) for d in pd.date_range(a, b)]
        lines("ncaab", urls).to_csv(f, index=False)
    L = pd.read_csv(f); L["start"] = pd.to_datetime(L.start, utc=True); say("lines", len(L), int(L.cs.notna().sum()))
    from models import college_rating as C
    g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)]); g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid"); w = w.drop(columns=[c for c in ("h", "a", "season", "day", "hs", "as_") if c in w])
    j = j.merge(w[["gid"] + [c for c in ("live", "live_t", "own") if c in w]], on="gid"); j = j[j.own.astype(str).eq("True")]; j["date"] = j.day; j["cm"], j["ct"] = -j.cs, j.ct; j["ym"], j["yt"] = j.hs - j.as_, j.hs + j.as_; j = j.sort_values("start").reset_index(drop=True); say("matched", len(j), j.groupby("season").size().to_dict())
    shares("cbb margin", j, "live", "cm", "ym", -1, False); shares("cbb total", j, "live_t", "ct", "yt", 1, False)
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
