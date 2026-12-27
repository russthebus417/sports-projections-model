"""Does the wind edge on NFL unders survive when we only know a forecast? Also: NBA referees against the closing total, and where tonight's crew is posted."""
import json, math, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd
import config
from data import advanced
from models.elo import EloRatingEngine
from research import factor_lab as L
from research.factor_lab import say, S, NFL, H, Ref, E, D
from research.factor_lab2 import ols, boot

VAR = "wind_speed_10m,wind_gusts_10m,temperature_2m,precipitation"
SRC = {"era5": ("https://archive-api.open-meteo.com/v1/archive", VAR, {}, 2006), "forecast": ("https://historical-forecast-api.open-meteo.com/v1/forecast", VAR, {}, 2021),
       "day_before": ("https://previous-runs-api.open-meteo.com/v1/forecast", "wind_speed_10m_previous_day1,wind_gusts_10m_previous_day1,temperature_2m_previous_day1,precipitation_previous_day1", {"models": "gfs_seamless"}, 2021)}
lock, last = threading.Lock(), [0.]
def get(src, lat, lon, t):
    u, v, more, _ = SRC[src]
    for k in range(5):
        with lock: w = max(0, last[0] + .125 - time.time()); time.sleep(w); last[0] = time.time()
        try:
            r = S.get(u, params=dict(latitude=lat, longitude=lon, start_date=t.strftime("%Y-%m-%d"), end_date=(t + pd.Timedelta(hours=4)).strftime("%Y-%m-%d"), hourly=v, wind_speed_unit="mph", temperature_unit="fahrenheit", precipitation_unit="inch", timezone="UTC", **more), timeout=30)
            if r.status_code == 429: time.sleep(20 + 20 * k); continue
            if not r.ok: return None
            h = r.json()["hourly"]; i = [pd.Timestamp(x) for x in h["time"]]; k0 = min(range(len(i)), key=lambda j: abs((i[j] - t.tz_localize(None)).total_seconds())); c = v.split(","); a = [x for x in h[c[0]][k0:k0 + 4] if x is not None]
            return [h[c[0]][k0], float(np.mean(a)) if a else None, h[c[1]][k0], h[c[2]][k0], float(sum(x or 0 for x in h[c[3]][k0:k0 + 4]))]
        except Exception: time.sleep(2)
    return None

def wind():
    g = advanced.nflverse_games(); g = g[(g.season >= 2003) & g.home_score.notna()].sort_values(["gameday", "gametime"]); elo = EloRatingEngine("nfl"); rows = []
    for r in g.itertuples():
        neu = r.location == "Neutral"; p = elo.predict(r.home_team, r.away_team, neutral=neu); out = r.roof in ("outdoors", "open")
        rows.append(dict(id=r.game_id, season=r.season, day=r.gameday, home=r.home_team, neu=neu, start=pd.Timestamp(f"{r.gameday} {r.gametime if isinstance(r.gametime, str) else '13:00'}").tz_localize(E).tz_convert("UTC"), p=p["proj_total"], y=r.home_score + r.away_score, line=r.total_line, under=r.under_odds, out=out, seen=r.wind if out else np.nan, dome=float(not out)))
        elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=neu, season=r.season)
    d = pd.DataFrame(rows); d = d[(d.season >= 2006) & d.line.notna()].reset_index(drop=True); V = config.STADIUMS["nfl"]; now = {"STL": NFL["STL"][:2], "SD": NFL["SD"][:2], "OAK": NFL["OAK"][:2]}
    def spot(h):
        v = V.get({"LA": "LAR", "WAS": "WSH"}.get(h, h)) or V.get(h); return now[h] if h in now else (v.lat, v.lon) if v else NFL[h][:2]
    for src in SRC:
        f = D / f"wind_{src}.json"; got = json.loads(f.read_text()) if f.exists() else {}
        todo = [r for r in d[d.out & ~d.neu & (d.season >= SRC[src][3])].itertuples() if got.get(r.id) is None]
        with ThreadPoolExecutor(6) as ex: res = list(ex.map(lambda r: (r.id, get(src, *spot(r.home), r.start)), todo))
        got.update({k: v for k, v in res if v}); f.write_text(json.dumps(got)); x = d.id.map(got); d[src] = [v[0] if isinstance(v, list) else np.nan for v in x]; d[src + "3"] = [v[1] if isinstance(v, list) else np.nan for v in x]; d[src + "_t"] = [v[3] if isinstance(v, list) else np.nan for v in x]; d[src + "_r"] = [v[4] if isinstance(v, list) else np.nan for v in x]
        k = d[src].notna() & d.seen.notna(); say(src, "games", int(d[src].notna().sum()), "of", int((d.out & ~d.neu & (d.season >= SRC[src][3])).sum()), "corr with stadium wind", round(d[k][src].corr(d[k].seen), 2), "average", round(d[k][src].mean(), 1), "stadium", round(d[k].seen.mean(), 1))
    d["pay"] = np.where(d.under.fillna(-110) < 0, 100 / d.under.fillna(-110).abs(), d.under.fillna(-110) / 100)
    def bet(x, lab):
        x = x[x.y != x.line]
        if len(x) < 25: return
        w = (x.y < x.line).values; u = np.where(w, x.pay, -1.); lo, hi = boot(u, x.day.values); say(f"UNDER {lab:42s} n={len(x):4d} won {w.mean():.1%} return {u.mean():+.1%} (90% {lo:+.1%} to {hi:+.1%})")
    for c in ("seen", "era5", "era53", "forecast", "forecast3", "day_before", "day_before3"):
        for t in (8, 10, 12, 14, 16):
            for nm, x in (("2006-19", d[d.season < 2020]), ("2020-26", d[d.season >= 2020])): bet(x[x[c] >= t], f"{c}>={t} {nm}")
    z = d[d.forecast.notna()]; bet(z[z.forecast < 6], "forecast<6 (should lose)"); say("forecast>=10 by season", json.dumps({int(s): (len(q), round(float((q.y < q.line).mean()), 3)) for s, q in z[(z.forecast >= 10) & (z.y != z.line)].groupby("season")}))
    b, t = ols(z[["forecast"]].values, (z.y - z.line).values); say("line leftover per mph of forecast wind", np.round(b[1], 3), "t", np.round(t[1], 1)); b, t = ols(d[d.era5.notna()][["era5"]].values, (d.y - d.line)[d.era5.notna()].values); say("line leftover per mph of ERA5 wind", np.round(b[1], 3), "t", np.round(t[1], 1))
    # weather in our own total, in the units the live feed uses
    q = d[~d.neu & (d.era5.notna() | ~d.out)].copy(); q["w"] = q.era5.fillna(0); q["cold"] = (40 - q.era5_t).clip(lower=0).fillna(0); q["rain"] = q.era5_r.clip(upper=.5).fillna(0); q["w8"] = (q.w - 8).clip(lower=0); q["live"] = [(-.15 * max(0, w - 10) - .15 * max(0, w - 15) - .2 * max(0, w - 20) + (.02 * (t - 60) if t == t else 0) + (-.5 * min(3, max(1, r * 10)) if r > .02 else 0)) if o else 0. for w, t, r, o in zip(q.w, q.era5_t, q.rain, q.out)]
    old, new = q[q.season < 2020], q[q.season >= 2020]; y = lambda x: (x.y - x.p).values; base = y(new) - (y(old) - .514 * old.live).mean() - .514 * new.live.values; say(f"own total, unseen rmse with today's rule {np.sqrt(np.mean(base ** 2)):.3f}")
    for F in (["live"], ["live", "dome"], ["w", "dome"], ["w", "dome", "cold", "rain"], ["w8", "dome", "cold", "rain"], ["w8", "dome", "rain"]):
        b, t = ols(old[F].values, y(old)); b2, t2 = ols(new[F].values, y(new)); e = y(new) - b[0] - new[F].values @ b[1:]; g_ = base ** 2 - e ** 2; lo, hi = boot(g_, new.day.values); say(f"  {F} old {np.round(b[1:], 2)} t {np.round(t[1:], 1)} | new {np.round(b2[1:], 2)} t {np.round(t2[1:], 1)} | rmse {np.sqrt(np.mean(e ** 2)):.3f} gain {g_.mean():+.2f} ({lo:+.2f} to {hi:+.2f})")

def nba():
    for u in ("https://official.nba.com/wp-json/api/v1/get-game-officials?&date=2026-12-27", "https://official.nba.com/referee-assignments/", "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"):
        try:
            r = S.get(u, timeout=25); say("CREW", u[:70], r.status_code, len(r.text), " ".join(r.text.split())[:500])
            if "scoreboard" in u:
                i = r.json()["events"][-1]["id"]; say("CREW espn pregame", json.dumps(S.get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={i}", timeout=20).json().get("gameInfo", {}).get("officials"))[:300])
        except Exception as e: say("CREW", u[:60], repr(e)[:120])
    R = json.loads((D / "nba_refs.json").read_text()); g = H.load_multiseason_nba(); sch = pd.concat([pd.read_csv(f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_schedules/nba_schedule_{y}.csv", low_memory=False)[["game_id", "date", "home_abbreviation", "away_abbreviation"]] for y in sorted(g.season_end.unique())]); sch["day"] = pd.to_datetime(sch.date, utc=True, format="ISO8601").dt.tz_convert(E).dt.strftime("%Y-%m-%d"); nm = lambda x: H.norm_team("nba", str(x)); ids = {(a, nm(h), nm(b)): str(int(i)) for a, h, b, i in zip(sch.day, sch.home_abbreviation, sch.away_abbreviation, sch.game_id)}
    q = pd.DataFrame(dict(season=g.season_end, day=g.game_date.astype(str).str[:10], h=g.abbr_home, a=g.abbr_away, y=g.pts_home.astype(float) + g.pts_away.astype(float), ft=g.fta_home.astype(float) + g.fta_away.astype(float))).dropna().sort_values("day"); f = D / "nba_close.json"
    if f.exists(): C = json.loads(f.read_text())
    else:
        o = H.fetch_action_network_dates("nba", sorted({x.replace("-", "") for x in q.day[q.season >= 2023]})); k0 = next(iter(o)); say("odds sample", k0, json.dumps(o[k0], default=str)[:400]); C = {"|".join(map(str, k)): v.get("total") for k, v in o.items()}; f.write_text(json.dumps(C))
    say("closing totals", len(C)); key = lambda r: [C.get("|".join(z)) for z in ((r.day, r.h, r.a), (r.day, r.a, r.h), (r.day.replace("-", ""), r.h, r.a), (r.day.replace("-", ""), r.a, r.h))]
    for k in (60, 120):
        rt = Ref(k); f_ = 45.; n = 0; rows = []
        for r in q.itertuples():
            who = R.get(ids.get((r.day, r.h, r.a), ""), []); n += 1; line = next((x for x in key(r) if x), None); rows.append(dict(season=r.season, day=r.day, y=r.y, line=line, ref=3 * rt.get(who))); f_ += (r.ft - f_) / min(n, 400); rt.add(who, r.ft - f_)
        d = pd.DataFrame(rows).iloc[600:].dropna(); d["line"] = d.line.astype(float)
        for lab, x in (("to 2025", d[d.season < 2026]), ("2026-27", d[d.season >= 2026])):
            b, t = ols(x[["ref"]].values, (x.y - x.line).values); z = x[(x.ref.abs() >= x.ref.abs().quantile(.75)) & (x.y != x.line)]; w = (z.y > z.line) == (z.ref > 0); say(f"refs past the closing total k={k} {lab}: n={len(x)} slope {b[1]:+.2f} t={t[1]:+.1f} | strongest quarter: {w.mean():.1%} of {len(z)}")

if __name__ == "__main__":
    for fn in (nba, wind):
        try: fn()
        except Exception:
            import traceback; [say("ERR", l) for l in traceback.format_exc().splitlines()[-6:]]
