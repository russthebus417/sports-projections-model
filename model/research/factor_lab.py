"""Do travel, rest patterns, referees, weather or scheduling add anything to our forecasts?

For each sport: a walk-forward rating forecasts every game from earlier games only. What it misses is then explained with factors known before the
game. Each factor is fitted on the older seasons, on top of what the live model already counts (home edge, rest), and judged on newer seasons it
never saw. Referee numbers use only that referee's earlier games. python -m research.factor_lab nfl nba nhl mlb soccer"""
import io, json, math, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd, requests
from backtest import historical_data as H
from data import advanced
from models.elo import EloRatingEngine
from models.nba_context import CITIES, great_circle

S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"; D = Path("research/data"); D.mkdir(exist_ok=True)
E, C, M, P = "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"
def say(*a): print("PROP", *a, flush=True)

NFL = dict(ARI=(33.5, -112.3, "America/Phoenix"), ATL=(33.8, -84.4, E), BAL=(39.3, -76.6, E), BUF=(42.8, -78.8, E), CAR=(35.2, -80.9, E), CHI=(41.9, -87.6, C), CIN=(39.1, -84.5, E), CLE=(41.5, -81.7, E), DAL=(32.7, -97.1, C), DEN=(39.7, -105., M), DET=(42.3, -83., E), GB=(44.5, -88.1, C), HOU=(29.7, -95.4, C), IND=(39.8, -86.2, E), JAX=(30.3, -81.6, E), KC=(39., -94.5, C), LA=(34., -118.3, P), LAC=(34., -118.3, P), LV=(36.1, -115.2, P), MIA=(26., -80.2, E), MIN=(45., -93.3, C), NE=(42.1, -71.3, E), NO=(30., -90.1, C), NYG=(40.8, -74.1, E), NYJ=(40.8, -74.1, E), OAK=(37.8, -122.2, P), PHI=(39.9, -75.2, E), PIT=(40.4, -80., E), SD=(32.8, -117.1, P), SEA=(47.6, -122.3, P), SF=(37.4, -122., P), STL=(38.6, -90.2, C), TB=(28., -82.5, E), TEN=(36.2, -86.8, C), WAS=(38.9, -76.9, E))
NHL = dict(ANA=(33.8, -117.9, P), ARI=(33.5, -112.3, "America/Phoenix"), BOS=(42.4, -71.1, E), BUF=(42.9, -78.9, E), CAR=(35.8, -78.7, E), CBJ=(40., -83., E), CGY=(51., -114.1, M), CHI=(41.9, -87.7, C), COL=(39.7, -105., M), DAL=(32.8, -96.8, C), DET=(42.3, -83.1, E), EDM=(53.5, -113.5, M), FLA=(26.2, -80.3, E), LAK=(34., -118.3, P), MIN=(45., -93.1, C), MTL=(45.5, -73.6, E), NJD=(40.7, -74.2, E), NSH=(36.2, -86.8, C), NYI=(40.7, -73.7, E), NYR=(40.8, -74., E), OTT=(45.3, -75.9, E), PHI=(39.9, -75.2, E), PIT=(40.4, -80., E), SEA=(47.6, -122.4, P), SJS=(37.3, -121.9, P), STL=(38.6, -90.2, C), TBL=(27.9, -82.5, E), TOR=(43.6, -79.4, E), UTA=(40.8, -111.9, M), VAN=(49.3, -123.1, P), VGK=(36.1, -115.2, P), WPG=(49.9, -97.1, C), WSH=(38.9, -77., E))
for a, b in (("LA", "LAK"), ("NJ", "NJD"), ("SJ", "SJS"), ("TB", "TBL"), ("UTAH", "UTA")): NHL[a] = NHL[b]
off = lambda tz, t: t.astimezone(ZoneInfo(tz)).utcoffset().total_seconds() / 3600


class Ref:
    """Average leftover in an official's earlier games, pulled toward zero."""
    def __init__(self, k): self.k, self.s, self.n = k, defaultdict(float), defaultdict(int)
    def get(self, who): return float(np.mean([self.s[w] / (self.n[w] + self.k) for w in who])) if who else 0.0
    def add(self, who, v):
        for w in who: self.s[w] += v; self.n[w] += 1


class Sched:
    """Where each team last played, and how busy it has been."""
    def __init__(self, where): self.where, self.last, self.days, self.trip, self.home = where, {}, defaultdict(list), defaultdict(int), defaultdict(int)
    def look(self, t, at, start):
        x, here = self.last.get(t), self.where(at); days = self.days[t]; now = start.timestamp() / 86400
        if x is None or here is None or now - x[1] > 12: return dict(miles=0., east=0., west=0., busy=0., gap=5., hops=0.)
        shift = off(here[2], start) - off(x[0][2], start) if x[0] else 0.; miles = great_circle(x[0], here) if x[0] else 0.
        return dict(miles=miles / 1000, east=max(shift, 0), west=max(-shift, 0), busy=float(sum(now - d <= 7.2 for d in days)), gap=now - x[1], hops=0.)
    def add(self, t, at, start, home):
        self.last[t] = (self.where(at), start.timestamp() / 86400); self.days[t] = (self.days[t] + [start.timestamp() / 86400])[-12:]
        self.trip[t] = 0 if home else self.trip[t] + 1; self.home[t] = self.home[t] + 1 if home else 0


def fit(X, y, l):
    mu, sd = X.mean(0), X.std(0) + 1e-9; Z = (X - mu) / sd; b = np.linalg.solve(Z.T @ Z + np.eye(X.shape[1]) * l, Z.T @ (y - y.mean())); return lambda Q: y.mean() + (Q - mu) / sd @ b


def judge(sport, d, target, base, factors, cut, lines=None):
    """base: factors the live model already has. Each other factor is added alone, then all together."""
    d = d.dropna(subset=[target] + base + factors).reset_index(drop=True); old, new = d[d.season < cut], d[d.season >= cut]; days = new.day.astype(str).values
    u, ix = np.unique(days, return_inverse=True); rng = np.random.default_rng(1); W = rng.integers(0, len(u), (2000, len(u)))
    def gain(cols):
        a = fit(old[base].values.astype(float), old[target].values, 1.)(new[base].values.astype(float)); b = fit(old[base + cols].values.astype(float), old[target].values, 20.)(new[base + cols].values.astype(float)); y = new[target].values
        g = (y - a) ** 2 - (y - b) ** 2; s, n = np.bincount(ix, g), np.bincount(ix); q = s[W].sum(1) / n[W].sum(1); ra, rb = np.sqrt(np.mean((y - a) ** 2)), np.sqrt(np.mean((y - b) ** 2)); return ra, rb, float((q > 0).mean()), b - a
    def slope(x, f):      # points per unit, with the live factors held fixed, and how sure
        X = np.c_[np.ones(len(x)), x[base].values.astype(float), x[f].values.astype(float)]; y = x[target].values; A = np.linalg.pinv(X.T @ X); b = A @ X.T @ y; e = y - X @ b; return b[-1], b[-1] / (math.sqrt(max(A[-1, -1], 1e-12) * (e @ e) / max(len(x) - X.shape[1], 1)) + 1e-12)
    say(f"== {sport} {target}: fit {len(old)} games, unseen {len(new)}")
    for f in factors:
        if old[f].std() < 1e-9 or new[f].std() < 1e-9: continue
        a, b, p, _ = gain([f]); so, to = slope(old, f); sn, tn = slope(new, f); mk = ""
        if lines:
            z = d[d[lines].notna()]; z = z.assign(**{target: z[lines]}); keep = d[target].copy(); bb, tt = 0, 0
            X = np.c_[np.ones(len(z)), z[f].values.astype(float)]; y = z[lines].values; A = np.linalg.pinv(X.T @ X); q = A @ X.T @ y; e = y - X @ q; bb, tt = q[-1], q[-1] / math.sqrt(A[-1, -1] * (e @ e) / (len(z) - 2)); mk = f" | past the closing line {bb:+.3f} t={tt:+.1f}"
        say(f"{'KEEP ' if p > .95 and so * sn > 0 and abs(to) > 2 else '     '}{f:16s} old {so:+.3f} t={to:+.1f}  new {sn:+.3f} t={tn:+.1f}  rmse {a:.4f}->{b:.4f} better {p:.0%}{mk}")
    a, b, p, mv = gain(factors); say(f"ALL {sport} {target} rmse {a:.4f}->{b:.4f} better {p:.0%}, moves our number {np.abs(mv).mean():.2f} on average")


def walk(sport, g, where, officials, k, extra=None, neutral=lambda r: False, warm=300):
    """g: rows with season, day, start (aware), h, a, hs, as_. Leftovers from Elo and every factor."""
    e = EloRatingEngine(sport); sc = Sched(where); rt, rm = Ref(k), Ref(k); rows = []; bias = [0., 0.]; n = 0
    for r in g.itertuples():
        p = e.predict(r.h, r.a, neutral=neutral(r)); dm, dt = r.hs - r.as_ - p["proj_margin"], r.hs + r.as_ - p["proj_total"]; who = officials(r); at = r.h
        h, a = sc.look(r.h, at, r.start), sc.look(r.a, at, r.start); here = where(at); hour = r.start.astimezone(ZoneInfo(here[2] if here else E)).hour + r.start.minute / 60
        f = dict(season=r.season, day=r.day, margin=dm, total=dt, hb2b=float(h["gap"] < 1.4), ab2b=float(a["gap"] < 1.4), hrest=min(h["gap"], 4), arest=min(a["gap"], 4), hmiles=h["miles"], amiles=a["miles"], miles_gap=a["miles"] - h["miles"], miles_sum=a["miles"] + h["miles"],
                 a_east=a["east"], a_west=a["west"], h_east=h["east"], h_west=h["west"], busy_gap=a["busy"] - h["busy"], busy_sum=a["busy"] + h["busy"], a_trip=min(sc.trip[r.a], 6), h_first=float(sc.trip[r.h] >= 2), h_stand=min(sc.home[r.h], 6), matinee=float(hour < 15.5), late=float(hour >= 21),
                 a_clock=(off((where(r.a) or here)[2], r.start) - off(here[2], r.start)) if here else 0., ref_total=rt.get(who), ref_home=rm.get(who), refs=float(bool(who)))
        f["tired_east"] = f["ab2b"] * a["east"]; f["b2b_miles"] = f["ab2b"] * a["miles"] - f["hb2b"] * h["miles"]
        if extra: f.update(extra(r, dt))
        if n >= warm: rows.append(f)
        n += 1; w = 1 / min(n, 2000); bias[0] += w * (dt - bias[0]); bias[1] += w * (dm - bias[1]); rt.add(who, dt - bias[0]); rm.add(who, dm - bias[1])
        e.update(r.h, r.a, r.hs, r.as_, neutral=neutral(r), season=r.season); sc.add(r.h, at, r.start, True); sc.add(r.a, at, r.start, False)
    return pd.DataFrame(rows)

TRAVEL = ["hmiles", "amiles", "miles_gap", "a_east", "a_west", "h_east", "h_west", "tired_east", "b2b_miles", "busy_gap", "a_trip", "h_first", "h_stand", "matinee", "late", "a_clock"]


def cached(name, make):
    f = D / f"{name}.json"
    if f.exists() and f.stat().st_size > 100: return json.loads(f.read_text())
    x = make(); f.write_text(json.dumps(x)); return x


def nfl():
    g = advanced.nflverse_games(); g = g[(g.season >= 2003) & g.home_score.notna()].sort_values(["gameday", "gametime"]); elo = EloRatingEngine("nfl"); rt, rm = Ref(20), Ref(20); rows = []; b = [0., 0.]; n = 0; grass = {}
    home = g[g.location == "Home"].assign(turf=lambda x: ~x.surface.fillna("grass").str.contains("grass"), dome=lambda x: x.roof.isin(["dome", "closed"])).groupby(["season", "home_team"])[["turf", "dome"]].mean()
    for r in g.itertuples():
        neu = r.location == "Neutral"; p = elo.predict(r.home_team, r.away_team, neutral=neu); dm, dt = r.home_score - r.away_score - p["proj_margin"], r.home_score + r.away_score - p["proj_total"]; H_, A_ = NFL.get(r.home_team), NFL.get(r.away_team)
        t = pd.Timestamp(f"{r.gameday} {r.gametime if isinstance(r.gametime, str) else '13:00'}").tz_localize(E); hr = t.hour + t.minute / 60; clock = off(A_[2], t) - off(E, t); who = [r.referee] if isinstance(r.referee, str) else []
        out = r.roof in ("outdoors", "open"); wind = r.wind if out and r.wind == r.wind else 0.; temp = r.temp if out and r.temp == r.temp else 65.; hd = home.dome.get((r.season, r.away_team), 0); ht = home.turf.get((r.season, r.away_team), 0); turf = float("grass" not in str(r.surface))
        hh, ar = (r.home_rest, r.away_rest) if r.home_rest == r.home_rest else (7, 7)
        rows.append(dict(season=r.season, day=r.gameday, margin=dm, total=dt, rest_gap=max(-4, min(4, hh - ar)), neutral=float(neu), line_m=r.home_score - r.away_score - r.spread_line, line_t=r.home_score + r.away_score - r.total_line, miles=0 if neu else great_circle(A_, H_) / 1000, a_early=float(hr < 14 and clock <= -2), a_body=min(0, clock) * (hr < 14), night_west=float(hr >= 19) * -clock,
            a_short=float(ar <= 4 and hh <= 4), h_bye=float(hh >= 13), a_bye=float(ar >= 13), div=float(r.div_game), dome_cold=float(hd > .5 and out and temp < 40), warm_cold=float(out and temp < 35 and r.away_team in ("MIA", "TB", "JAX", "ARI", "LAC", "LA", "LV", "NO", "HOU", "SD", "OAK", "SF")), surface_new=abs(turf - ht), altitude=float(r.home_team == "DEN" and not neu), late_season=max(0, r.week - 12), playoff=float(r.game_type != "REG"),
            wind=wind, wind15=max(0, wind - 15), cold=max(0, 40 - temp), hot=max(0, temp - 80), dome=float(not out), turf=turf, night=float(hr >= 19), thursday=float(r.weekday == "Thursday"), ref_total=rt.get(who), ref_home=rm.get(who)))
        n += 1; w = 1 / min(n, 1000); b[0] += w * (dt - b[0]); b[1] += w * (dm - b[1]); rt.add(who, dt - b[0]); rm.add(who, dm - b[1]); elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=neu, season=r.season)
    d = pd.DataFrame(rows); d = d[d.season >= 2006]
    judge("nfl", d, "margin", ["rest_gap", "neutral"], ["miles", "a_early", "a_body", "night_west", "a_short", "h_bye", "a_bye", "div", "dome_cold", "warm_cold", "surface_new", "altitude", "playoff", "ref_home"], 2020, "line_m")
    judge("nfl", d, "total", ["wind15", "neutral"], ["wind", "cold", "hot", "dome", "turf", "div", "night", "thursday", "late_season", "playoff", "altitude", "miles", "a_early", "a_short", "ref_total"], 2020, "line_t")


def nba():
    g = H.load_multiseason_nba(); say("nba seasons", g.groupby("season_end").size().to_dict()); g["start"] = pd.to_datetime(g.scheduled_start_utc, utc=True, errors="coerce"); g["day"] = g.game_date.astype(str).str[:10]
    g["start"] = g.start.fillna(pd.to_datetime(g.day + " 19:30").dt.tz_localize(E).dt.tz_convert("UTC")); O = {}
    for tag in ("espn_nba_official_seasons", "espn_nba_officials"):
        try:
            j = S.get(f"https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases/tags/{tag}", timeout=30).json(); names = [a["name"] for a in j.get("assets", []) if a["name"].endswith(".csv")]; say("nba refs", tag, names[-8:], len(names))
        except Exception as e: say("nba refs", tag, repr(e)[:100])
    sch = []
    for y in sorted(g.season_end.unique()):
        try: sch.append(pd.read_csv(f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_schedules/nba_schedule_{y}.csv", low_memory=False)[["game_id", "date", "home_abbreviation", "away_abbreviation"]])
        except Exception as e: say("nba sched", y, repr(e)[:80])
    sch = pd.concat(sch); sch["day"] = pd.to_datetime(sch.date, utc=True, format="ISO8601").dt.tz_convert(E).dt.strftime("%Y-%m-%d"); nm = lambda x: H.norm_team("nba", str(x)); ids = {(d, nm(h), nm(a)): int(i) for d, h, a, i in zip(sch.day, sch.home_abbreviation, sch.away_abbreviation, sch.game_id)}
    keys = [(d, h, a) for d, h, a in zip(g.day, g.abbr_home, g.abbr_away)]; want = [ids[k] for k in keys if k in ids]; say("nba matched to ESPN", len(want), "of", len(g))
    def one(i):
        for t in range(3):
            try: return str(i), [x["fullName"] for x in S.get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={i}", timeout=20).json().get("gameInfo", {}).get("officials", [])]
            except Exception: time.sleep(1 + t)
        return str(i), []
    def make():
        with ThreadPoolExecutor(12) as ex: return dict(ex.map(one, want))
    R = cached("nba_refs", make); say("nba games with refs", sum(bool(v) for v in R.values()), "officials", len({w for v in R.values() for w in v}))
    q = pd.DataFrame(dict(season=g.season_end, day=g.day, start=g.start, h=g.abbr_home, a=g.abbr_away, hs=g.pts_home.astype(float), as_=g.pts_away.astype(float), rid=[str(ids.get(k, "")) for k in keys])).dropna().sort_values("start")
    al = dict(GS="GSW", NO="NOP", NY="NYK", SA="SAS", UTAH="UTA", WSH="WAS"); W = lambda t: CITIES.get(al.get(t, t)); say("nba unknown cities", {t for t in q.h if W(t) is None})
    d = walk("nba", q, W, lambda r: R.get(r.rid, []), 60); d["altitude"] = q.h.isin(["DEN", "UTA"]).astype(float).values[300:]; last = sorted(q.season.unique())[-2]; base = ["hb2b", "ab2b", "hrest", "arest", "altitude"]
    judge("nba", d, "margin", base, TRAVEL + ["ref_home"], last); judge("nba", d, "total", base, ["miles_sum", "busy_sum", "a_trip", "matinee", "late", "a_east", "h_first", "ref_total"], last)


def nhl():
    g = H.load_multiseason_nhl(); say("nhl seasons", g.groupby("season_end").size().to_dict()); g["start"] = pd.to_datetime(g.scheduled_start_utc, utc=True, errors="coerce")
    def one(i):
        for t in range(4):
            try:
                r = S.get(f"https://api-web.nhle.com/v1/gamecenter/{i}/right-rail", timeout=20)
                if r.status_code == 429: time.sleep(4 + 4 * t); continue
                return str(i), [x["fullName"]["default"] if isinstance(x.get("fullName"), dict) else x.get("default") for x in (r.json().get("gameInfo") or {}).get("referees", [])]
            except Exception: time.sleep(1 + t)
        return str(i), []
    def make():
        with ThreadPoolExecutor(8) as ex: return dict(ex.map(one, g.game_id.astype(int)))
    R = cached("nhl_refs", make); say("nhl games with refs", sum(bool(v) for v in R.values()), "referees", len({w for v in R.values() for w in v}))
    q = pd.DataFrame(dict(season=g.season_end, day=g.game_date.astype(str).str[:10], start=g.start, h=g.home_abbr, a=g.away_abbr, hs=g.home_score.astype(float), as_=g.away_score.astype(float), rid=g.game_id.astype(int).astype(str))).dropna().sort_values("start")
    say("nhl unknown cities", {t for t in q.h if t not in NHL}); d = walk("nhl", q, NHL.get, lambda r: [w for w in R.get(r.rid, []) if w], 60); last = sorted(q.season.unique())[-2]; base = ["hb2b", "ab2b", "hrest", "arest"]
    judge("nhl", d, "margin", base, TRAVEL + ["ref_home"], last); judge("nhl", d, "total", base, ["miles_sum", "busy_sum", "a_trip", "matinee", "late", "a_east", "ref_total"], last)


def mlb():
    def make():
        out = []
        for y in range(2019, 2027):
            for a, b in (("03-15", "05-15"), ("05-16", "07-10"), ("07-11", "08-31"), ("09-01", "11-10")):
                for t in range(3):
                    try:
                        j = S.get("https://statsapi.mlb.com/api/v1/schedule", params=dict(sportId=1, startDate=f"{y}-{a}", endDate=f"{y}-{b}", hydrate="officials,weather,venue(location,fieldInfo,timezone),probablePitcher,team", gameTypes="R,F,D,L,W"), timeout=90).json(); break
                    except Exception: time.sleep(3)
                for x in j.get("dates", []):
                    for g in x["games"]:
                        t_ = g["teams"]; v = g.get("venue", {}); c = (v.get("location") or {}).get("defaultCoordinates") or {}; w = g.get("weather") or {}
                        if g["status"].get("codedGameState") != "F" or t_["home"].get("score") is None: continue
                        out.append(dict(pk=g["gamePk"], season=y, day=g["officialDate"], start=g["gameDate"], h=t_["home"]["team"]["abbreviation"], a=t_["away"]["team"]["abbreviation"], hs=t_["home"]["score"], as_=t_["away"]["score"], lat=c.get("latitude"), lon=c.get("longitude"), elev=(v.get("location") or {}).get("elevation"), tz=(v.get("timeZone") or {}).get("id"), venue=v.get("id"),
                                        turf=(v.get("fieldInfo") or {}).get("turfType"), temp=w.get("temp"), wind=w.get("wind"), sky=w.get("condition"), dn=g.get("dayNight"), sg=g.get("seriesGameNumber"), ngs=g.get("gamesInSeries"), ump=next((o["official"]["fullName"] for o in g.get("officials", []) if o["officialType"] == "Home Plate"), None), hp=(t_["home"].get("probablePitcher") or {}).get("id"), ap=(t_["away"].get("probablePitcher") or {}).get("id")))
        return out
    g = pd.DataFrame(cached("mlb_games", make)).drop_duplicates("pk"); g["start"] = pd.to_datetime(g.start, utc=True); g = g.sort_values("start"); say("mlb", g.groupby("season").size().to_dict(), "umpires", g.ump.notna().mean().round(3), "weather", g.temp.notna().mean().round(3), "coords", g.lat.notna().mean().round(3))
    V = {}; [V.setdefault(h, (la, lo, tz)) for h, la, lo, tz in zip(g.h, g.lat, g.lon, g.tz) if la == la and tz]; park = Ref(40); arm = Ref(12); lastn = {}
    def extra(r, dt):
        s = str(r.wind); mph = float((re.match(r"(\d+)", s) or [0, 0])[1]); out = 1 if "Out" in s else -1 if "In From" in s else 0; roof = float("Dome" in str(r.sky) or "Closed" in str(r.sky)); T = float(r.temp) if str(r.temp).isdigit() else 72.; day = r.dn == "day"
        f = dict(park=park.get([r.venue]), arms=arm.get([w for w in (r.hp, r.ap) if w == w and w]), temp=0. if roof else T - 72, wind_out=0. if roof else mph * out, roof=roof, day_game=float(day), after_night_h=float(day and lastn.get(r.h) == (pd.Timestamp(r.day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d") + "night"), after_night_a=float(day and lastn.get(r.a) == (pd.Timestamp(r.day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d") + "night"),
                 opener=float(r.sg == 1), getaway=float(r.sg == r.ngs), late_series=float((r.sg or 1) >= 3), turf=float("Art" in str(r.turf)), summer=float(r.start.month in (7, 8)), september=float(r.start.month >= 9))
        park.add([r.venue], dt); arm.add([w for w in (r.hp, r.ap) if w == w and w], dt); lastn[r.h] = lastn[r.a] = str(r.day) + str(r.dn); return f
    d = walk("mlb", g, V.get, lambda r: [r.ump] if isinstance(r.ump, str) else [], 40, extra); d["hrest"], d["arest"] = d.hrest.clip(0, 2), d.arest.clip(0, 2)
    judge("mlb", d, "total", ["park", "arms"], ["temp", "wind_out", "roof", "ref_total", "day_game", "after_night_h", "after_night_a", "opener", "getaway", "turf", "summer", "september", "miles_sum", "a_east", "busy_sum"], 2025)
    judge("mlb", d, "margin", ["park"], ["hmiles", "amiles", "miles_gap", "a_east", "a_west", "h_east", "h_west", "a_trip", "h_first", "h_stand", "hrest", "arest", "after_night_h", "after_night_a", "day_game", "opener", "getaway", "a_clock", "ref_home"], 2025)


def soccer():
    out = []
    for lg, div in (("EPL", "E0"), ("La Liga", "SP1"), ("Serie A", "I1"), ("Bundesliga", "D1"), ("Ligue 1", "F1")):
        for y in range(13, 27):
            try: c = pd.read_csv(io.BytesIO(S.get(f"https://www.football-data.co.uk/mmz4281/{y:02d}{y + 1:02d}/{div}.csv", timeout=30).content), encoding="latin-1", on_bad_lines="skip")
            except Exception as e: say("soccer", lg, y, repr(e)[:60]); continue
            c = c.dropna(subset=["HomeTeam", "FTHG"]); pick = next((k for k in (("AvgCH", "AvgCD", "AvgCA"), ("PSCH", "PSCD", "PSCA"), ("BbAvH", "BbAvD", "BbAvA"), ("AvgH", "AvgD", "AvgA")) if k[0] in c), None); p = 1 / c[list(pick)].apply(pd.to_numeric, errors="coerce"); p = p.div(p.sum(axis=1), axis=0)
            ou = next((k for k in (("AvgC>2.5", "AvgC<2.5"), ("BbAv>2.5", "BbAv<2.5"), ("Avg>2.5", "Avg<2.5")) if k[0] in c), None); o = 1 / c[list(ou)].apply(pd.to_numeric, errors="coerce") if ou else None
            out.append(pd.DataFrame(dict(lg=lg, season=2000 + y, day=pd.to_datetime(c.Date, dayfirst=True, format="mixed"), time=c.get("Time"), h=c.HomeTeam, a=c.AwayTeam, hs=c.FTHG.astype(float), as_=c.FTAG.astype(float), ref=c.get("Referee"), ph=p.iloc[:, 0], pa=p.iloc[:, 2], po=o.iloc[:, 0] / o.sum(axis=1) if o is not None else np.nan)))
    g = pd.concat(out).sort_values("day"); say("soccer", len(g), g.groupby("season").size().to_dict(), "refs", g.groupby("lg").ref.apply(lambda x: x.notna().mean()).round(2).to_dict()); A, B = defaultdict(float), defaultdict(float); last = {}; busy = defaultdict(list); rt, rm = Ref(40), Ref(40); rows = []; lv = defaultdict(lambda: [math.log(1.5), math.log(1.2)]); seas = {}
    for r in g.itertuples():
        for t in (r.h, r.a):
            if seas.get(t) != r.season: A[t] *= .75; B[t] *= .75; seas[t] = r.season
        l = lv[r.lg]; lh, la = math.exp(l[0] + A[r.h] - B[r.a]), math.exp(l[1] + A[r.a] - B[r.h]); dm, dt = r.hs - r.as_ - lh + la, r.hs + r.as_ - lh - la; who = [r.ref.strip()] if isinstance(r.ref, str) else []; rest = lambda t: min((r.day - last[t]).days, 14) if t in last else 7; hr, ar = rest(r.h), rest(r.a); w = r.day.weekday(); hour = float(str(r.time)[:2]) if isinstance(r.time, str) and str(r.time)[:2].isdigit() else 15.
        rows.append(dict(season=r.season, day=r.day.date(), margin=dm, total=dt, zero=float(r.lg == "EPL"), line_m=(r.hs > r.as_) * 1. - (r.hs < r.as_) * 1. - r.ph + r.pa, line_t=float(r.hs + r.as_ > 2.5) - r.po if r.po == r.po else np.nan, rest_gap=hr - ar, h_short=float(hr <= 3), a_short=float(ar <= 3), both_short=float(hr <= 4 and ar <= 4), long_break=float(min(hr, ar) >= 12), midweek=float(w in (1, 2, 3)), night=float(hour >= 19), early=float(hour <= 13), opening=float(r.day.month == 8), finish=float(r.day.month in (5, 6)), empty=float(pd.Timestamp("2020-05-01") <= r.day <= pd.Timestamp("2021-05-20")), ref_total=rt.get(who), ref_home=rm.get(who)))
        k = .035; A[r.h] += k * (r.hs - lh); B[r.a] -= k * (r.hs - lh); A[r.a] += k * (r.as_ - la); B[r.h] -= k * (r.as_ - la); l[0] += .002 * (r.hs - lh); l[1] += .002 * (r.as_ - la); rt.add(who, dt); rm.add(who, dm); last[r.h] = last[r.a] = r.day
    d = pd.DataFrame(rows); d = d[d.season >= 2015]; F = ["rest_gap", "h_short", "a_short", "both_short", "long_break", "midweek", "night", "early", "opening", "finish", "empty"]
    judge("soccer", d, "margin", ["zero"], F, 2024, "line_m"); judge("soccer", d, "total", ["zero"], F, 2024, "line_t"); e = d[d.zero == 1].assign(zero=0.); judge("epl referees", e, "margin", ["zero"], ["ref_home"], 2024, "line_m"); judge("epl referees", e, "total", ["zero"], ["ref_total"], 2024, "line_t")


if __name__ == "__main__":
    for s in sys.argv[1:] or ["nfl", "nba", "nhl", "mlb", "soccer"]:
        t = time.time()
        try: globals()[s]()
        except Exception:
            import traceback; [say("ERR", s, l) for l in traceback.format_exc().splitlines()[-6:]]
        say(s, "took", round(time.time() - t), "s")
