import traceback, json, time
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
from research.opens import *
from research.factor_lab import D
def cbb():
    from research.college_study import nm
    from models import college_rating as C
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False, usecols=["gid", "live", "live_t", "own"]); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)])
    g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w, on="gid"); j = j[j.own.astype(str).eq("True")]; b = pd.DataFrame(dict(date=j.day, h=j.h, a=j.a, neutral=j.neutral))
    study("CBB spread", b.assign(o=j.live, y=j.hs - j.as_, c=-j.cs, op=-j.os), "margin", 30, (.5, .8), ((1, 2), (2, 3), (3, 4), (4, 6), (6, 30)), 10, 90); study("CBB total", b.assign(o=j.live_t, y=j.hs + j.as_, c=j.ct, op=j.ot), "total", 30, (.5, .8), ((1, 3), (3, 5), (5, 7), (7, 40)), 15, 90)
def pro(s):
    from research import early_lines as E
    from backtest import historical_data as H
    win = s in ("nhl", "mlb"); m = pd.read_csv(D / (f"pastlines_{s}_win_o50.csv" if win else f"pastlines_{s}_margin_om.csv")); t = pd.read_csv(D / f"pastlines_{s}_total_ot.csv"); op = E.openers(s, set(t.date) | set(m.date)); say(s, "openers", len(op))
    f = lambda q, k: [(op.get((r.date, r.a, r.h)) or ({}, {}))[0].get(k) for r in q.itertuples()]
    if not win:
        v = pd.to_numeric(pd.Series(f(m, "spread_home")), errors="coerce"); study(s.upper() + " spread", m.rename(columns=dict(om="o", cm="c", ym="y")).assign(op=-v.values), "margin", 15 if s == "nba" else 30, (.5, .8), ((1, 2), (2, 3), (3, 5), (5, 30)) if s == "nba" else ((1, 2), (2, 3), (3, 20)), 12, 60 if s == "nba" else 100)
    v = pd.to_numeric(pd.Series(f(t, "total")), errors="coerce"); study(s.upper() + " total", t.rename(columns=dict(ot="o", ct="c", yt="y")).assign(op=v.values), "total", 15 if s != "nfl" else 30, (.5, .8) if s != "nhl" else (1., .5), dict(nba=((1, 3), (3, 5), (5, 7), (7, 40)), nfl=((1, 2), (2, 3), (3, 20)), nhl=((.2, .4), (.4, .6), (.6, 5)), mlb=((.3, .6), (.6, 1.), (1., 6)))[s], dict(nba=12, nfl=10, nhl=1.5, mlb=2.5)[s], 60 if s != "nfl" else 100)
def cfb():
    S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
    def get(q):
        y, w, st = q
        for k in range(4):
            try:
                r = S.get("https://api.actionnetwork.com/web/v2/scoreboard/ncaaf", params={"bookIds": "15,30,68,69,71,75", "division": "FBS", "season": y, "week": w, "seasonType": st}, timeout=40)
                if r.status_code == 200: return r.json()
            except Exception: pass
            time.sleep(2 * k + 1)
        return {}
    W = [(y, w, "reg") for y in range(2019, 2027) for w in range(1, 17)] + [(y, 1, "post") for y in range(2019, 2027)]; out = {}
    with ThreadPoolExecutor(6) as ex: res = list(ex.map(get, W))
    for j in res:
        for g in j.get("games") or []:
            two = {x["id"]: x for x in g.get("teams") or []}; h = two.get(g.get("home_team_id"), {}).get("full_name"); a = two.get(g.get("away_team_id"), {}).get("full_name"); e = ((g.get("markets") or {}).get("30") or {}).get("event") or {}
            sp = [o["value"] for o in e.get("spread") or [] if o.get("side") == "home" and not o.get("is_live")]; to = [o["value"] for o in e.get("total") or [] if o.get("side") == "over" and not o.get("is_live")]
            if h and a and (sp or to): out[g["id"]] = (g["start_time"][:16], h, a, sp[0] if sp else "", to[0] if to else "")
    say("cfb openers", len(out)); v = list(out.values())
    for i in range(0, len(v), 40): print("CSV", "|".join(";".join(map(str, r)) for r in v[i:i + 40]), flush=True)
for f in (cfb, cbb, lambda: pro("nba"), lambda: pro("nhl"), lambda: pro("mlb"), lambda: pro("nfl")):
    try: f()
    except Exception: say("ERROR", traceback.format_exc()[-1000:].replace("\n", " / "))
