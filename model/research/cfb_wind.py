"""Does the NFL wind rule work for college football? The rule was fixed first, from the NFL: under at the closing total when the kickoff forecast is 10 mph or more.
Also: how much wind and rain should move our own college total, fitted on older seasons and judged on newer ones."""
import json, time, re
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd
from data import multibook_free as M
from models import college_rating as C
from research import wind_check as K
from research.college_study import get, nm
from research.factor_lab import say, S, D
from research.factor_lab2 import ols, boot

def cached(name, make):
    f = D / f"{name}.json"
    if f.exists() and f.stat().st_size > 100: return json.loads(f.read_text())
    x = make(); f.write_text(json.dumps(x)); return x

def lines():
    out = []
    def one(q):
        y, t, k = q; j = get(f"{M.BASE}/ncaaf?bookIds={M.REQUEST_IDS}&period=game&season={y}&seasonType={t}&week={k}&division=FBS"); r = []
        for g in M.parse_games({**j, "_captured_utc": "2026-01-01T00:00:00+00:00"}, sport="ncaaf") if j else []:
            md = lambda k: (lambda v: float(np.median(v)) if v else None)([getattr(l, k) for l in g["lines"] if getattr(l, k, None) is not None]); r.append([str(g["id"]), str(g["commence_time"]), nm(g["home_team"]), nm(g["away_team"]), md("total"), md("open_total"), md("under_price")])
        return r
    with ThreadPoolExecutor(6) as p:
        for r in p.map(one, [(y, t, k) for y in range(2017, 2027) for t, W in (("reg", range(0, 17)), ("post", range(1, 4))) for k in W]): out += r
    return out

def venues():
    out = {}
    def one(q):
        y, t, k = q; j = get(f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={y}&seasontype={t}&week={k}&groups=80&limit=300"); r = {}
        for e in j.get("events") or []:
            v = e["competitions"][0].get("venue") or {}; ad = v.get("address") or {}; r[str(e["id"])] = [v.get("fullName"), v.get("indoor"), ad.get("city"), ad.get("state")]
        return r
    with ThreadPoolExecutor(6) as p:
        for r in p.map(one, [(y, t, k) for y in range(2017, 2027) for t, W in ((2, range(1, 17)), (3, (1,))) for k in W]): out.update(r)
    return out

SKIP = ("live", "numberfire", "accuscore", "teamrankings")
def closes(ids):
    def one(i):
        try: it = get(f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/events/{i}/competitions/{i}/odds?limit=40").get("items") or []
        except Exception: return i, None
        ok = [x for x in it if isinstance(x.get("overUnder"), (int, float)) and 25 <= x["overUnder"] <= 95 and not any(s in x["provider"]["name"].lower() for s in SKIP)]; u = [x["underOdds"] for x in ok if isinstance(x.get("underOdds"), (int, float)) and -135 <= x["underOdds"] <= 125 and abs(x["underOdds"]) >= 100]
        op = [((x.get("open") or {}).get("total") or {}).get("american") for x in ok]; op = [float(o) for o in op if o and str(o).replace(".", "").isdigit()]
        return i, [float(np.median([x["overUnder"] for x in ok])), float(np.median(u)) if u else None, len(ok), float(np.median(op)) if op else None] if ok else None
    with ThreadPoolExecutor(12) as p: return {k: v for k, v in p.map(one, ids) if v}

ST = dict(AL="Alabama", AK="Alaska", AZ="Arizona", AR="Arkansas", CA="California", CO="Colorado", CT="Connecticut", DE="Delaware", FL="Florida", GA="Georgia", HI="Hawaii", ID="Idaho", IL="Illinois", IN="Indiana", IA="Iowa", KS="Kansas", KY="Kentucky", LA="Louisiana", ME="Maine", MD="Maryland", MA="Massachusetts", MI="Michigan", MN="Minnesota", MS="Mississippi", MO="Missouri", MT="Montana", NE="Nebraska", NV="Nevada", NH="New Hampshire", NJ="New Jersey", NM="New Mexico", NY="New York", NC="North Carolina", ND="North Dakota", OH="Ohio", OK="Oklahoma", OR="Oregon", PA="Pennsylvania", RI="Rhode Island", SC="South Carolina", SD="South Dakota", TN="Tennessee", TX="Texas", UT="Utah", VT="Vermont", VA="Virginia", WA="Washington", WV="West Virginia", WI="Wisconsin", WY="Wyoming", DC="District of Columbia")
def places(cs):
    def one(c):
        city, st = c.split("|")
        for t in range(3):
            try:
                r = S.get("https://geocoding-api.open-meteo.com/v1/search", params=dict(name=city, count=20, language="en", format="json"), timeout=20).json().get("results") or []; m = [x for x in r if x.get("country_code") == "US" and x.get("admin1") == ST.get(st)]; return c, [m[0]["latitude"], m[0]["longitude"]] if m else None
            except Exception: time.sleep(2)
        return c, None
    with ThreadPoolExecutor(5) as p: return dict(p.map(one, cs))

def main():
    g = pd.concat([C.tidy("ncaaf", pd.read_csv(C.FILES["ncaaf"].format(season=y), low_memory=False)) for y in range(2016, 2027)]); w, _ = C.walk("ncaaf", g); w = w[w.own & (w.season >= 2017)].copy(); w["hk"], w["ak"] = w.hn.map(nm), w.an.map(nm)
    l = pd.DataFrame(cached("cfb_lines", lines), columns=["id", "t", "hk", "ak", "line", "open", "under"]); l["t"] = pd.to_datetime(l.t, utc=True, format="ISO8601"); say("line rows", len(l), l[l.line.notna()].groupby(l.t.dt.year).size().to_dict()); V = cached("cfb_venues", venues); say("venues", len(V))
    d = w.merge(l.drop_duplicates("id"), on=["hk", "ak"], how="left"); d.loc[(d.start - d.t).abs() > pd.Timedelta(hours=20), ["line", "open", "under"]] = np.nan; d = d.sort_values("line", na_position="last").drop_duplicates("gid"); v = d.gid.map(V); d = d[[isinstance(x, list) for x in v]].copy(); Q = cached("cfb_closes", lambda: closes(list(d.gid))); q = d.gid.map(Q); mine = [isinstance(x, list) for x in q]
    both = d[mine].assign(e=[x[0] for x in q if isinstance(x, list)]).dropna(subset=["line"]); say("ESPN closes", sum(mine), "of", len(d), "| same games in both sources", len(both), "average gap", round(float((both.e - both.line).abs().mean()), 2))
    d["line"] = [x[0] if isinstance(x, list) else y for x, y in zip(q, d.line)]; d["under"] = [x[1] if isinstance(x, list) else y for x, y in zip(q, d.under)]; d["open"] = [x[3] if isinstance(x, list) and x[3] else y for x, y in zip(q, d.open)]; v = d.gid.map(V); d["indoor"] = [x[1] if isinstance(x, list) else None for x in v]; d["city"] = [f"{x[2]}|{x[3]}" if isinstance(x, list) and x[2] and x[3] else None for x in v]
    P = cached("cfb_places", lambda: places(sorted(d.city.dropna().unique()))); say("cities", len(P), "found", sum(x is not None for x in P.values())); d["at"] = d.city.map(P); d["out"] = d.indoor.eq(False) & d["at"].notna(); d["y"] = d.hs + d.as_; say("games", len(d), "outdoor and placed", int(d.out.sum()), "indoor", int(d.indoor.eq(True).sum()), "with a closing total by season", d[d.line.notna()].groupby("season").size().to_dict())
    for src, lo, need in (("forecast", 2021, False), ("era5", 2017, True), ("day_before", 2024, True)):
        f = D / f"cfb_wind_{src}.json"; got = json.loads(f.read_text()) if f.exists() else {}; hi = 2020 if src == "era5" else 2026
        todo = [r for r in d[d.out & d.season.between(lo, hi) & (d.line.notna() | (not need))].itertuples() if r.gid not in got]
        with ThreadPoolExecutor(6) as ex: res = list(ex.map(lambda r: (r.gid, K.get(src, *r.at, r.start)), todo))
        got.update({k: x for k, x in res if x}); f.write_text(json.dumps(got)); x = d.gid.map(got); d[src] = [q[0] if isinstance(q, list) else np.nan for q in x]; d[src + "_r"] = [q[4] if isinstance(q, list) else np.nan for q in x]; say(src, "asked", len(todo), "have", int(d[src].notna().sum()), "average mph", round(d[src].mean(), 1))
    d["pay"] = [(100 / -u if u < 0 else u / 100) if u == u and u is not None and -130 <= u <= 120 else 100 / 110 for u in d.under]
    def bet(x, lab, col="line"):
        x = x[x[col].notna() & (x.y != x[col])]
        if len(x) < 25: return say(f"UNDER {lab} n={len(x)} too few")
        q = (x.y < x[col]).values; u = np.where(q, x.pay if col == "line" else 100 / 110, -1.); lo, hi = boot(u, x.day.values); say(f"UNDER {lab:44s} n={len(x):4d} won {q.mean():.1%} return {u.mean():+.1%} (90% {lo:+.1%} to {hi:+.1%})")
    a = d[d.season >= 2021]; bet(a[a.forecast >= 10], "THE RULE: forecast>=10, 2021-26"); bet(a[a.forecast < 6], "forecast<6"); bet(a[a.forecast.between(6, 9.99)], "forecast 6-10"); bet(a[a.indoor.eq(True)], "indoors"); bet(a[a.forecast >= 10], "forecast>=10 at the opening total", "open")
    for t in (12, 14, 16, 20): bet(a[a.forecast >= t], f"forecast>={t}")
    for s in range(2021, 2027): bet(a[(a.season == s) & (a.forecast >= 10)], f"forecast>=10 season {s}")
    bet(d[d.era5 >= 10], "measured>=10, 2017-20"); bet(d[d.era5 < 6], "measured<6, 2017-20"); bet(d[d.day_before >= 10], "day before>=10, 2024-26")
    for lab, q in (("line over 60", a[(a.forecast >= 10) & (a.line >= 60)]), ("line 50-60", a[(a.forecast >= 10) & a.line.between(50, 59.9)]), ("line under 50", a[(a.forecast >= 10) & (a.line < 50)]), ("rain .05+ in", a[a.forecast_r >= .05])): bet(q, lab)
    z = a[a.forecast.notna() & a.line.notna()]; b, t = ols(z[["forecast"]].values, (z.y - z.line).values); say("line leftover per mph of forecast wind", np.round(b[1], 3), "t", np.round(t[1], 1), len(z)); z = z[z.open.notna()]; b, t = ols(z[["forecast"]].values, (z.line - z.open).values); say("how far the line itself moves per mph, open to close", np.round(b[1], 3), "t", np.round(t[1], 1))
    e = d[(d.season >= 2021) & (d.forecast.notna() | d.indoor.eq(True))].copy(); e["left"] = e.y - e.pt; e["r"] = e.forecast_r.fillna(0).clip(upper=.5); old, new = e[e.season <= 2023], e[e.season >= 2024]
    for w0 in (6, 8, 10):
        for F in ("wind", "wind+rain"):
            X = lambda q: np.c_[(q.forecast.fillna(0) - w0).clip(lower=0), q.r] if "+" in F else np.c_[(q.forecast.fillna(0) - w0).clip(lower=0)]
            b, t = ols(X(old), old.left.values); b2, t2 = ols(X(new), new.left.values); mid = (X(old) @ b[1:]).mean(); y = new.left.values - old.left.mean(); mv = X(new) @ b[1:] - mid; g_ = y ** 2 - (y - mv) ** 2; lo, hi = boot(g_, new.day.values); say(f"OWN from {w0} mph {F}: old {np.round(b[1:], 2)} t {np.round(t[1:], 1)} | new {np.round(b2[1:], 2)} t {np.round(t2[1:], 1)} | center {-mid:+.2f} | unseen gain {g_.mean():+.2f} of {np.mean(y ** 2):.0f} (90% {lo:+.2f} to {hi:+.2f}) n {len(old)}/{len(new)}")
if __name__ == "__main__": main()
