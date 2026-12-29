"""How far this season's closing lines sat from the LIVE college basketball rating and the full NHL model, printed as the starting record for past_lines.py."""
import traceback, json, gzip, base64
from concurrent.futures import ProcessPoolExecutor
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.college_study import nm
from models import college_rating as C
import college as U, college_rosters as B
G = None; BEGIN = None
def day(d):
    try:
        r = U.hoops_rating(2027, G, d, BEGIN); k = G[G.day == d]; return [(x.gid, d, x.h, x.a, *map(float, r.predict(x.h, x.a, x.neutral))) for x in k.itertuples() if x.h in r.m and x.a in r.m]
    except Exception as e: return [("ERR", d, repr(e)[:150], "", 0., 0.)]
def cbb():
    global G, BEGIN
    G = C.tidy("ncaab", C.read("ncaab", 2027)); BEGIN = B.current(2027); days = [d for d in sorted(G.day.unique()) if d >= "2026-11-10"]; day(days[-1]); out = []
    with ProcessPoolExecutor(4) as ex:
        for r in ex.map(day, days): out += r
    bad = [o for o in out if o[0] == "ERR"]; say("days", len(days), "errors", len(bad), bad[:2]); p = pd.DataFrame([o for o in out if o[0] != "ERR"], columns=["gid", "day", "h", "a", "pm", "pt"])
    L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = G.copy(); g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid")[["gid", "cs", "ct", "hs", "as_"]].merge(p, on="gid"); j["dm"], j["dt"] = -j.cs - j.pm, j.ct - j.pt
    y = j.hs - j.as_; k = j.dm.notna(); say("cbb rows", len(j), "our miss", round(float(np.sqrt(((y - j.pm)[k] ** 2).mean())), 3), "close", round(float(np.sqrt(((y + j.cs)[k] ** 2).mean())), 3), "avg diff", round(float(j.dm.mean()), 2), round(float(j.dt.mean()), 2)); return [["ncaab", r.gid, r.day, r.h, r.a, None if np.isnan(r.dm) else round(r.dm, 1), None if np.isnan(r.dt) else round(r.dt, 1), None] for r in j.itertuples() if not (np.isnan(r.dm) and np.isnan(r.dt))]
def nhl():
    w = pd.read_csv(D / "pastlines_nhl_win_o50.csv"); t = pd.read_csv(D / "pastlines_nhl_total_ot.csv"); d = w.merge(t[["date", "h", "a", "ot", "ct"]], on=["date", "h", "a"], how="outer"); d = d[d.date >= "2026-10-01"]; f = lambda x, n: None if x is None or np.isnan(x) else round(float(x), n)
    return [["nhl", f"r{i}", r.date, r.h, r.a, None, f(r.ct - r.ot, 2), f(r.cw - r.o50, 3)] for i, r in enumerate(d.itertuples())]
if __name__ == "__main__":
    try:
        rows = nhl(); say("nhl", len(rows), sorted({r[3] for r in rows})); rows += cbb(); s = base64.b64encode(gzip.compress(json.dumps(rows, separators=(",", ":")).encode(), 9)).decode()
        for i in range(0, len(s), 1000): say("SEED", f"{i//1000:04d}", s[i:i + 1000])
    except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
