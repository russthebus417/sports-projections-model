"""Do playing styles matter more in bad weather, and are there other football situations we undercount?

Decided before looking:
 * Style = a team's share of plays that are runs, and its yards a run and a pass, from EARLIER games only (this season, leaning on last season early).
 * Bad weather = wind over 8 mph (per 10 mph), rain (0.1+ inch over the game), cold (under 35F).
 * College is fitted on 2018-22 and judged on 2023-26; NFL on 2006-18 and 2019-26.
 * KEEP needs: same sign in both halves, |t| > 2 in the older half, and a smaller miss on the newer half in 95% of reshuffles.
 * "past the closing line" says whether the books already count it. Only something past the line could be bet.
"""
import json, traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd
from data import advanced
from models import college_rating as C
from models.elo import EloRatingEngine
from research import factor_lab as L
from research.cfb_wind import SKIP, cached
from research.college_study import get
from research.factor_lab import say, D, S
from research.factor_lab2 import boot

API = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event="


def boxes(ids):
    def one(i):
        try: j = get(API + str(i))
        except Exception: return i, None
        out = {}
        for t in ((j or {}).get("boxscore") or {}).get("teams") or []:
            s = {x["name"]: x.get("displayValue") for x in t.get("statistics") or []}
            try: out[str(t["team"]["id"])] = [int(s["rushingAttempts"]), float(s["rushingYards"]), int(str(s["completionAttempts"]).replace("/", "-").split("-")[1]), float(s["netPassingYards"])]
            except Exception: pass
        return i, out if len(out) == 2 else None
    with ThreadPoolExecutor(10) as p: return {k: v for k, v in p.map(one, ids) if v}


def spreads(ids):
    def one(i):
        try: it = get(f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/events/{i}/competitions/{i}/odds?limit=40").get("items") or []
        except Exception: return i, None
        v = [x["spread"] for x in it if isinstance(x.get("spread"), (int, float)) and abs(x["spread"]) <= 60 and not any(s in x["provider"]["name"].lower() for s in SKIP)]
        return i, float(np.median(v)) if v else None
    with ThreadPoolExecutor(12) as p: return {k: v for k, v in p.map(one, ids) if v is not None}


class Style:
    """Runs, run yards, passes, pass yards for and against, before each game."""
    AVG = np.array([36., 160., 31., 225.])
    def __init__(self, avg=None): self.now, self.old, self.s = defaultdict(lambda: [np.zeros(8), 0]), {}, None; self.avg = np.tile(self.AVG if avg is None else avg, 2)
    def season(self, s):
        if s != self.s:
            self.old = {t: (v + 3 * self.avg) / (n + 3) for t, (v, n) in self.now.items() if n >= 4}; self.now.clear(); self.s = s
    def look(self, t):
        v, n = self.now[t] if t in self.now else (np.zeros(8), 0); b = (v + 4 * self.old.get(t, self.avg)) / (n + 4)
        return dict(run=b[0] / (b[0] + b[2]), ypr=b[1] / b[0], ypa=b[3] / b[2], drun=b[5] / b[4], dpass=b[7] / b[6], n=n)
    def add(self, t, mine, theirs): x = self.now[t]; x[0] = x[0] + np.r_[mine, theirs]; x[1] += 1


def features(d, box, avg=None):
    """d: gid, season, start, h, a, wind, rain, temp, out. Adds the style and weather columns."""
    s = Style(avg); last = {}; rows = []; day = lambda q: [r for r in q]
    for _, q in d.groupby("day", sort=True):
        for r in q.itertuples():
            s.season(r.season); h, a = s.look(r.h), s.look(r.a); gap = lambda t: min((r.start - last[t]).total_seconds() / 86400, 21) if t in last and (r.start - last[t]).days < 60 else 7
            rows.append(dict(gid=r.gid, hrun=h["run"], arun=a["run"], hypr=h["ypr"], aypr=a["ypr"], hypa=h["ypa"], aypa=a["ypa"], hedge=h["ypr"] - a["ypr"] + a["drun"] - h["drun"], pedge=h["ypa"] - a["ypa"] + a["dpass"] - h["dpass"], n=min(h["n"], a["n"]), hgap=gap(r.h), agap=gap(r.a)))
        for r in q.itertuples():
            last[r.h] = last[r.a] = r.start; b = box.get(r.gid)
            if b and r.h in b and r.a in b: s.add(r.h, b[r.h], b[r.a]); s.add(r.a, b[r.a], b[r.h])
    d = d.merge(pd.DataFrame(rows), on="gid"); W = ((d.wind.fillna(0) - 8).clip(lower=0) / 10).where(d.out, 0.); R = (d.rain.fillna(0) >= .1).astype(float).where(d.out, 0.); K = ((35 - d.temp.fillna(60)).clip(lower=0) / 20).where(d.out, 0.)
    d["w"], d["wet"], d["cold"] = W, R, K; d["bad"] = W + .5 * R; d["style"] = 10 * (d.hrun - d.arun); d["runs"] = 10 * (d.hrun + d.arun - (d.hrun + d.arun).mean())      # per 10 points of run share
    for k, v in (("wind", W), ("rain", R), ("cold", K), ("bad", d.bad)): d["style_x_" + k] = d["style"] * v; d["runs_x_" + k] = d.runs * v
    d["runedge_x_bad"] = d.hedge * d.bad; d["passedge_x_bad"] = d.pedge * d.bad; d["option"] = (d.hrun >= .68).astype(float) - (d.arun >= .68); d["options"] = ((d.hrun >= .68) | (d.arun >= .68)).astype(float); d["option_x_bad"] = d.option * d.bad
    d["prep"] = d.option * ((np.where(d.option > 0, d.agap, d.hgap) >= 12)); d["rest"] = (d.hgap - d.agap).clip(-7, 7); d["bye_h"], d["bye_a"] = (d.hgap >= 12).astype(float), (d.agap >= 12).astype(float); d["short"] = (d.agap <= 5.5).astype(float) - (d.hgap <= 5.5)
    return d


def groups(d, tag):
    """Plain averages from the run-heavy team's side: how it did against our number and against the line."""
    d = d.assign(side=np.where(d.hrun >= d.arun, 1, -1)); big = d["style"].abs() / 10; run = np.maximum(d.hrun, d.arun); ypr = np.where(d.side > 0, d.hypr, d.aypr); windy = d.out & (d.wind >= 12); wet = d.wet > 0; bad = windy | wet; calm = ~bad & d.out
    hi, top = run.quantile(.9), np.nanquantile(ypr, .67); el = (run >= hi) & (ypr >= top)
    def row(lab, m):
        x = d[m]
        if len(x) < 15: return say(tag, f"{lab:52s} n={len(x)} too few")
        o = []
        for nm, v in (("side: ours", x.margin * x.side), ("line", x.line_m * x.side), ("total: ours", x.total), ("line", x.line_t)):
            v = v.dropna(); o.append(f"{nm} {v.mean():+.1f} (t {v.mean() / (v.std() / np.sqrt(len(v))):+.1f}, n {len(v)})" if len(v) > 10 else nm + " -")
        c = (x.line_m * x.side).dropna(); c = c[c != 0]; say(tag, f"{lab:52s} n={len(x):4d} | " + " | ".join(o) + f" | run team covered {np.mean(c > 0):.0%}, over {np.mean(x.line_t[x.line_t.notna() & (x.line_t != 0)] > 0):.0%}")
    say(tag, "elite run team = run share", round(hi, 3), "+ and yards a run", round(float(top), 2), "+")
    for lab, m in (("bad weather, all games", bad), ("windy 12+", windy), ("windy 16+", d.out & (d.wind >= 16)), ("rain .1+", wet), ("rain .3+", d.out & (d.rain >= .3)), ("wind 12+ and rain", windy & wet), ("under 32F", d.out & (d.temp < 32)), ("elite run team, bad weather", el & bad), ("elite run team, calm", el & calm), ("run share gap .12+, bad weather", (big >= .12) & bad), ("run share gap .12+, calm", (big >= .12) & calm),
                   ("option team (68%+ runs), any weather", run >= .68), ("option team, bad weather", (run >= .68) & bad), ("option team, calm", (run >= .68) & calm), ("option team, other side had 12+ days", (run >= .68) & (np.where(d.side > 0, d.agap, d.hgap) >= 12)), ("both pass-first, bad weather", (np.maximum(d.hrun, d.arun) < .5) & bad), ("both pass-first, calm", (np.maximum(d.hrun, d.arun) < .5) & calm), ("both run-first, bad weather", (np.minimum(d.hrun, d.arun) > .56) & bad), ("bowl games", d.bowl > 0), ("bowl, option team", (d.bowl > 0) & (run >= .68)), ("bowl, bad weather", (d.bowl > 0) & bad)):
        row(lab, m)


def college():
    g = pd.concat([C.tidy("ncaaf", pd.read_csv(C.FILES["ncaaf"].format(season=y), low_memory=False)) for y in range(2016, 2027)]); w, _ = C.walk("ncaaf", g); w = w[w.season >= 2017].copy()
    V, Q, P = (json.loads((D / f"cfb_{k}.json").read_text()) for k in ("venues", "closes", "places")); B = cached("cfb_boxes", lambda: boxes(list(w.gid))); SP = cached("cfb_spreads", lambda: spreads(list(w[w.own].gid))); say("college games", len(w), "boxes", len(B), "spreads", len(SP))
    E = {k: json.loads((D / f"cfb_wind_{k}.json").read_text()) for k in ("era5", "forecast")}; x = [E["era5"].get(i) or E["forecast"].get(i) for i in w.gid]
    for k, i in (("wind", 0), ("temp", 3), ("rain", 4)): w[k] = [float(q[i]) if q and q[i] is not None else np.nan for q in x]
    w["out"] = [isinstance(V.get(i), list) and V[i][1] is False and q is not None for i, q in zip(w.gid, x)]
    d = features(w.sort_values("start"), B); d = d[d.own & (d.season >= 2018)].copy(); y, t = d.hs - d.as_, d.hs + d.as_; d["margin"], d["total"] = y - d.pm, t - d.pt
    cs = d.gid.map(SP); say("home spread sign check", round(float(np.corrcoef(cs.fillna(0), d.pm)[0, 1]), 2)); d["line_m"] = y + cs; d["line_t"] = t - d.gid.map(lambda i: Q[i][0] if isinstance(Q.get(i), list) else np.nan)
    mo = d.start.dt.tz_convert("America/New_York"); d["bowl"] = (((mo.dt.month == 12) & (mo.dt.day >= 15)) | (mo.dt.month == 1)).astype(float); d["fav"] = d.pm.clip(-30, 30) / 10; d["bowl_x_fav"] = d.bowl * d.fav; d["bigfav"] = (d.pm.abs() - 21).clip(lower=0) / 10
    lat = {}; 
    for i, h in zip(d.gid, d.h):
        c = V.get(i); p = P.get(f"{c[2]}|{c[3]}") if isinstance(c, list) and c[2] and c[3] else None
        if p: lat.setdefault(h, p[0])
    south = lambda t: float(lat.get(t, 40) < 33.5); d["warm_cold"] = [(south(a) - south(h)) * k for h, a, k in zip(d.h, d.a, d.cold)]; d["late"] = (d.start.dt.tz_convert("America/New_York").dt.month >= 11).astype(float); d["home"] = 1. - d.neutral.astype(float)
    say("covered", {k: int(d[k].notna().sum()) for k in ("margin", "line_m", "line_t", "wind")}, "option games", int(d.options.sum())); groups(d, "CFB")
    L.judge("ncaaf", d, "margin", ["style", "home"], ["style_x_wind", "style_x_rain", "style_x_cold", "style_x_bad", "runedge_x_bad", "passedge_x_bad", "option", "option_x_bad", "prep", "rest", "bye_h", "bye_a", "short", "warm_cold", "bowl_x_fav"], 2023, "line_m")
    L.judge("ncaaf", d, "margin", ["home"], ["style", "hedge", "pedge"], 2023, "line_m")
    L.judge("ncaaf", d, "total", ["home"], ["w", "wet", "cold", "bad", "runs", "options", "bowl", "late", "bigfav", "bye_h", "bye_a"], 2023, "line_t")
    L.judge("ncaaf", d, "total", ["w", "wet", "runs"], ["runs_x_wind", "runs_x_rain", "runs_x_cold", "runs_x_bad"], 2023, "line_t")
    d[["gid", "season", "day", "hab", "aab", "hs", "as_", "pm", "pt", "wind", "rain", "temp", "out", "hrun", "arun", "line_m", "line_t", "bowl"]].to_csv(D / "situations_ncaaf.csv", index=False)


def nfl():
    g = advanced.nflverse_games(); g = g[(g.season >= 2003) & g.home_score.notna()].sort_values(["gameday", "gametime"]); al = {"OAK": "LV", "SD": "LAC", "STL": "LA", "LAR": "LA"}; f = lambda t: al.get(t, t); B = defaultdict(dict); elo = EloRatingEngine("nfl")
    T = pd.concat([pd.read_csv(f"https://github.com/nflverse/nflverse-data/releases/download/stats_team/stats_team_week_{y}.csv", low_memory=False) for y in range(2003, 2027)]); sk = "sacks_suffered" if "sacks_suffered" in T else "sacks"; key = {}
    for r in g.itertuples(): key[(r.season, r.week, f(r.home_team))] = key[(r.season, r.week, f(r.away_team))] = r.game_id
    for s, k, t, c, ry, a, py, q in T[["season", "week", "team", "carries", "rushing_yards", "attempts", "passing_yards", sk]].fillna(0).itertuples(index=False):
        i = key.get((s, k, f(t)))
        if i: B[i][f(t)] = [c, ry, a + q, py]
    J = {}
    for n in ("era5", "forecast"):
        p = D / f"wind_{n}.json"; J.update({k: v for k, v in (json.loads(p.read_text()) if p.exists() else {}).items() if v})
    rows = []
    for r in g.itertuples():
        neu = r.location == "Neutral"; p = elo.predict(r.home_team, r.away_team, neutral=neu); o = r.roof in ("outdoors", "open"); q = J.get(r.game_id); y, t = r.home_score - r.away_score, r.home_score + r.away_score
        rows.append(dict(gid=r.game_id, season=r.season, day=r.gameday, start=pd.Timestamp(f"{r.gameday} {r.gametime if isinstance(r.gametime, str) else '13:00'}").tz_localize("America/New_York").tz_convert("UTC"), h=f(r.home_team), a=f(r.away_team), out=o, wind=r.wind if r.wind == r.wind else q[0] if q else np.nan, temp=r.temp if r.temp == r.temp else np.nan, rain=q[4] if q and q[4] is not None else np.nan,
                         margin=y - p["proj_margin"], total=t - p["proj_total"], line_m=y - r.spread_line, line_t=t - r.total_line, home=1. - neu, bowl=float(r.game_type != "REG"), rest_gap=max(-4, min(4, (r.home_rest or 7) - (r.away_rest or 7)))))
        elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=neu, season=r.season)
    d = features(pd.DataFrame(rows), B, np.array([27., 115., 36., 225.])); d = d[d.season >= 2006].copy(); say("nfl games", len(d), "with box", sum(i in B for i in d.gid), "rain known", int(d.rain.notna().sum())); groups(d, "NFL")
    L.judge("nfl", d, "margin", ["style", "home", "rest_gap"], ["style_x_wind", "style_x_rain", "style_x_cold", "style_x_bad", "runedge_x_bad", "passedge_x_bad"], 2019, "line_m")
    L.judge("nfl", d, "margin", ["home", "rest_gap"], ["style", "hedge", "pedge"], 2019, "line_m")
    L.judge("nfl", d, "total", ["home"], ["w", "wet", "cold", "bad", "runs"], 2019, "line_t"); L.judge("nfl", d, "total", ["w", "wet", "runs"], ["runs_x_wind", "runs_x_rain", "runs_x_cold", "runs_x_bad"], 2019, "line_t")


if __name__ == "__main__":
    for f in (college, nfl):
        try: f()
        except Exception: say("ERROR", f.__name__, traceback.format_exc()[-1500:].replace("\n", " / "))
