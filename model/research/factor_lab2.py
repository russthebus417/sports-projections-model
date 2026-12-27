"""Second look at what survived factor_lab.py. python -m research.factor_lab2"""
import math, json
from collections import defaultdict
import numpy as np, pandas as pd
from research import factor_lab as L
from research.factor_lab import say, NFL, NHL, H, Ref, E, great_circle, off
from data import advanced
from models.elo import EloRatingEngine
from models.adjustments import nfl_weather_delta

def ols(X, y):
    X = np.c_[np.ones(len(X)), X]; A = np.linalg.pinv(X.T @ X); b = A @ X.T @ y; e = y - X @ b; return b, b / np.sqrt(np.diag(A) * (e @ e) / (len(y) - X.shape[1]))
def boot(v, days):
    u, ix = np.unique(days, return_inverse=True); r = np.random.default_rng(2).integers(0, len(u), (3000, len(u))); s, n = np.bincount(ix, v), np.bincount(ix); q = s[r].sum(1) / n[r].sum(1); return np.percentile(q, [5, 95])

def nfl():
    g = advanced.nflverse_games(); g = g[(g.season >= 2003) & g.home_score.notna()].sort_values(["gameday", "gametime"]); elo = EloRatingEngine("nfl"); rows = []
    for r in g.itertuples():
        neu = r.location == "Neutral"; p = elo.predict(r.home_team, r.away_team, neutral=neu); out = r.roof in ("outdoors", "open"); known = r.wind == r.wind
        rows.append(dict(season=r.season, day=r.gameday, p=p["proj_total"], y=r.home_score + r.away_score, line=r.total_line, over=r.over_odds, under=r.under_odds, out=float(out), known=float(known), wind=r.wind if out and known else 0., temp=r.temp if out and r.temp == r.temp else 65., live=nfl_weather_delta(dict(roof="open", wind_speed_10m=r.wind, temperature_2m=r.temp))["delta_total"] if out and known else 0., div=float(r.div_game), dome=float(not out)))
        elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=neu, season=r.season)
    d = pd.DataFrame(rows); d = d[d.season >= 2006].reset_index(drop=True); say("nfl outdoor games with wind recorded", d[d.out == 1].groupby("season").known.mean().round(2).to_dict())
    d["w10"] = (d.wind - 10).clip(lower=0); d["w2"] = d.wind ** 2 / 100; old, new = d[d.season < 2020], d[d.season >= 2020]
    say("closing-line leftover by wind (actual total minus line):"); d["left"] = d.y - d.line
    for name, x in (("2006-19", d[d.season < 2020]), ("2020-26", d[d.season >= 2020])):
        for lab, k in (("dome", x.dome == 1), ("0-7", (x.known == 1) & (x.out == 1) & (x.wind <= 7)), ("8-12", (x.out == 1) & x.wind.between(8, 12)), ("13-17", (x.out == 1) & x.wind.between(13, 17)), ("18+", (x.out == 1) & (x.wind >= 18))):
            z = x[k & x.line.notna()]; u = z[z.y != z.line]; say(f"  {name} {lab:6s} n={len(z)} left {z.left.mean():+.2f} our miss {(z.y - z.p).mean():+.2f} live rule {z.live.mean():+.2f} | under won {(u.y < u.line).mean():.1%}")
    for t in (10, 12, 13, 15, 18):
        for name, x in (("2006-19", d[d.season < 2020]), ("2020-26", d[d.season >= 2020])):
            z = x[(x.out == 1) & (x.wind >= t) & x.line.notna() & (x.y != x.line)]; w = (z.y < z.line).values; pr = z.under.fillna(-110).values; pay = np.where(pr < 0, 100 / np.abs(pr), pr / 100); u = np.where(w, pay, -1.); lo, hi = boot(u, z.day.values); say(f"UNDER wind>={t} {name} n={len(z)} won {w.mean():.1%} return {u.mean():+.1%} (90% {lo:+.1%} to {hi:+.1%})")
    by = {int(s): (len(z), round(float((z.y < z.line).mean()), 3)) for s, z in d[(d.out == 1) & (d.wind >= 13) & (d.y != d.line)].groupby("season")}; say("under wind>=13 by season", json.dumps(by))
    z = d[(d.div == 1) & (d.y != d.line)]; say("under in division games", {n: (len(x), round(float((x.y < x.line).mean()), 3)) for n, x in (("2006-19", z[z.season < 2020]), ("2020-26", z[z.season >= 2020]))})
    y = lambda x: (x.y - x.p).values; rm = lambda e: float(np.sqrt(np.mean(e ** 2)))
    c0 = y(old).mean()
    say(f"unseen rmse: no weather {rm(y(new) - c0):.3f}, live rule at its live strength (half) {rm(y(new) - (y(old) - .514 * old.live).mean() - .514 * new.live.values):.3f}, live rule in full {rm(y(new) - (y(old) - old.live).mean() - new.live.values):.3f}")
    for F in (["live"], ["wind"], ["w10"], ["wind", "dome"], ["live", "dome"], ["w10", "dome"], ["wind", "dome", "w2"]):
        b, t = ols(old[F].values, y(old)); q = b[0] + new[F].values @ b[1:]; base = y(new) - (y(old) - .514 * old.live).mean() - .514 * new.live.values; g_ = base ** 2 - (y(new) - q) ** 2; lo, hi = boot(g_, new.day.values); say(f"  {F} coef {np.round(b[1:], 3)} t {np.round(t[1:], 1)} unseen rmse {rm(y(new) - q):.3f}, gain in squared miss over live {g_.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f})")
    b, t = ols(d[["wind", "dome"]].values, y(d)); say("all seasons wind, dome", np.round(b, 3), np.round(t, 1))

EAST = {"nba": set("ATL BOS BKN CHA CHI CLE DET IND MIA MIL NY ORL PHI TOR WSH NYK WAS".split()), "nhl": set("BOS BUF CAR CBJ DET FLA MTL NJD NYI NYR OTT PHI PIT TBL TOR WSH NJ TB".split())}
def region(sport):
    g = getattr(H, "load_multiseason_" + sport)(); hs, as_ = (g.pts_home, g.pts_away) if sport == "nba" else (g.home_score, g.away_score); h, a = (g.abbr_home, g.abbr_away) if sport == "nba" else (g.home_abbr, g.away_abbr)
    al = dict(GS="GSW", NO="NOP", NY="NYK", SA="SAS", UTAH="UTA", WSH="WAS"); W = (lambda t: L.CITIES.get(al.get(t, t))) if sport == "nba" else NHL.get; q = pd.DataFrame(dict(season=g.season_end, day=g.game_date.astype(str).str[:10], h=h, a=a, hs=hs.astype(float), as_=as_.astype(float))).dropna().sort_values("day"); noon = pd.Timestamp("2026-01-15 17:00", tz="UTC")
    for k in (40, 100, 250):
        e = EloRatingEngine(sport); gap = {}; rows = []; bias = 0.; n = 0; S = [0., 0.]; cur = None
        for r in q.itertuples():
            if r.season != cur: S = [S[0] * .3, S[1] * .3]; cur = r.season
            p = e.predict(r.h, r.a); m = r.hs - r.as_ - p["proj_margin"] - bias; eh, ea = r.h in EAST[sport], r.a in EAST[sport]; sg = (eh - ea) * 1.; wh, wa = W(r.h), W(r.a); clock = off(wa[2], noon) - off(wh[2], noon)
            rows.append(dict(season=r.season, day=r.day, y=m, sg=sg, clock=clock, far=abs(clock), adj=sg * S[0] / (S[1] + k)))
            if sg: S[0] += sg * m; S[1] += 1
            n += 1; bias += (m) / min(n, 3000); e.update(r.h, r.a, r.hs, r.as_, season=r.season)
        d = pd.DataFrame(rows).iloc[400:]; x = d[d.sg != 0]
        if k == 40:
            for s, z in d.groupby("season"):
                c, t = ols(z[["clock"]].values, z.y.values); w = z[z.sg != 0]; c2, t2 = ols(w[["sg"]].values, w.y.values); c3, t3 = ols(z[["far"]].values, z.y.values); say(sport, s, f"clock {c[1]:+.3f} t={t[1]:+.1f} | East beat our number by {c2[1]:+.3f} t={t2[1]:+.1f} | zones apart either way {c3[1]:+.3f} t={t3[1]:+.1f}")
            c, t = ols(d[["clock", "sg"]].values, d.y.values); say(sport, "together: clock", round(c[1], 3), "t", round(t[1], 1), "| East", round(c[2], 3), "t", round(t[2], 1)); w = d[d.sg == 0]; c, t = ols(w[["clock"]].values, w.y.values); say(sport, "clock inside one conference", round(c[1], 3), "t", round(t[1], 1), len(w))
        last = sorted(d.season.unique())[-2]
        for nm, z in (("older", d[(d.season < last)]), ("newest two", d[d.season >= last])):
            g_ = z.y.values ** 2 - (z.y - z.adj).values ** 2; lo, hi = boot(g_, z.day.values); c, t = ols(z[["adj"]].values, z.y.values); say(sport, f"learned East-West gap k={k} {nm}: squared miss gain {g_.mean():+.3f} (90% {lo:+.3f} to {hi:+.3f}), slope {c[1]:.2f} t={t[1]:+.1f}, avg size {z.adj[z.sg != 0].abs().mean():.2f}")

def refs():
    """NBA referees and totals: other ways to count them."""
    R = json.loads((L.D / "nba_refs.json").read_text()); g = H.load_multiseason_nba(); sch = pd.concat([pd.read_csv(f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_schedules/nba_schedule_{y}.csv", low_memory=False)[["game_id", "date", "home_abbreviation", "away_abbreviation"]] for y in sorted(g.season_end.unique())]); sch["day"] = pd.to_datetime(sch.date, utc=True, format="ISO8601").dt.tz_convert(E).dt.strftime("%Y-%m-%d"); nm = lambda x: H.norm_team("nba", str(x)); ids = {(d, nm(h), nm(a)): str(int(i)) for d, h, a, i in zip(sch.day, sch.home_abbreviation, sch.away_abbreviation, sch.game_id)}
    q = pd.DataFrame(dict(season=g.season_end, day=g.game_date.astype(str).str[:10], h=g.abbr_home, a=g.abbr_away, hs=g.pts_home.astype(float), as_=g.pts_away.astype(float), ft=g.fta_home.astype(float) + g.fta_away.astype(float))).dropna().sort_values("day")
    for k in (30, 60, 120, 250):
        for what in ("points", "free throws"):
            e = EloRatingEngine("nba"); rt = Ref(k); b = f = 0.; n = 0; rows = []
            for r in q.itertuples():
                p = e.predict(r.h, r.a); t = r.hs + r.as_ - p["proj_total"]; who = R.get(ids.get((r.day, r.h, r.a), ""), []); n += 1; rows.append(dict(season=r.season, day=r.day, y=t - b, ref=3 * rt.get(who))); w = 1 / min(n, 400); x = t - b if what == "points" else r.ft - f; b += w * (t - b); f += w * (r.ft - f)
                rt.add(who, x); e.update(r.h, r.a, r.hs, r.as_, season=r.season)
            d = pd.DataFrame(rows).iloc[600:]; o, z = d[d.season < 2026], d[d.season >= 2026]; c, t = ols(o[["ref"]].values, o.y.values); c2, t2 = ols(z[["ref"]].values, z.y.values); g_ = (z.y - c[0]).values ** 2 - (z.y - c[0] - c[1] * z.ref).values ** 2; lo, hi = boot(g_, z.day.values); say(f"nba refs by {what} k={k}: old {c[1]:+.2f} t={t[1]:+.1f}, new {c2[1]:+.2f} t={t2[1]:+.1f}, moves total {(c[1] * z.ref).abs().mean():.2f}, squared miss gain {g_.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f}) of {np.mean((z.y - c[0]) ** 2):.0f}")

if __name__ == "__main__":
    for f in (nfl, lambda: region("nba"), lambda: region("nhl"), refs):
        try: f()
        except Exception:
            import traceback; [say("ERR", l) for l in traceback.format_exc().splitlines()[-6:]]
