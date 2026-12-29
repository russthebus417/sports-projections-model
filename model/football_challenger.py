"""Football weather and pass/rush matchup challengers, isolated from published plays.

Coefficients are conservative research hypotheses, not fitted or approved for production.
The first available pregame baseline/challenger/market triplet is frozen per metric.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import unicodedata
from zoneinfo import ZoneInfo

VERSION = "football_context_v1"
SPORTS = {"nfl", "ncaaf"}
VARIANTS = ("weather", "matchup", "combined")
# Explicit neutral-site location, by stadium name only (GNIS feature 1709879).
# https://geographic.org/geographic_names/usaname.php?fid=usageo_1599&uni=1709879
# https://navysports.com/sports/2022/5/25/navy-marine-corps-memorial-stadium.aspx
NEUTRAL_VENUES = {"navymarinecorpsmemorialstadium": (38.984834, -76.5069057, "open")}
US_STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming".split("|")))



def finite(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)


def clip(x, low, high):
    return max(low, min(high, x))


def iso(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError):
        return None


def norm(x):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(x or "")).lower())


def extract_venue(comp):
    v = comp.get("venue") or {}
    status = comp.get("roofStatus")
    if isinstance(status, dict):
        status = status.get("name") or status.get("description")
    return {"name": v.get("fullName"), "indoor": v.get("indoor"), "address": v.get("address") or {},
            "latitude": v.get("latitude"), "longitude": v.get("longitude"), "neutral": bool(comp.get("neutralSite")),
            "roof_status": status if isinstance(status, str) and status.lower() in ("open", "closed") else None}


def resolve_venue(v, known, geocode):
    """Use only the actual event venue, never the nominal home campus in neutral games."""
    if not v or not v.get("name"):
        return {"status": "venue_unavailable"}
    name = v["name"]
    result = {"venue": name, "neutral": bool(v.get("neutral")), "source": "ESPN event venue"}
    # Lookup is by venue name, not by either team's abbreviation.
    # A known retractable stadium needs explicit event-level status.
    match = next((x for x in known if norm(x.name) == norm(name)), None)
    specific = NEUTRAL_VENUES.get(norm(name))
    roof = match.roof if match else specific[2] if specific else None
    if roof == "retractable":
        status = str(v.get("roof_status") or "").lower()
        if status == "closed":
            return {**result, "status": "indoor", "roof": "retractable_closed"}
        if status != "open":
            return {**result, "status": "roof_unknown", "roof": "retractable"}
        roof = "open"
    if roof == "dome" or (roof is None and v.get("indoor") is True):
        return {**result, "status": "indoor", "roof": "dome" if roof == "dome" else "reported_indoor"}
    if roof not in ("open", "canopy") and v.get("indoor") is not False:
        return {**result, "status": "roof_unknown"}
    if match:
        lat, lon, precision = match.lat, match.lon, "stadium"
    elif specific:
        lat, lon, precision = specific[0], specific[1], "stadium"
        result["source"] = "ESPN event venue; GNIS stadium coordinates"
    elif finite(v.get("latitude")) and finite(v.get("longitude")) and abs(v["latitude"]) <= 90 and abs(v["longitude"]) <= 180:
        lat, lon, precision = v["latitude"], v["longitude"], "stadium"
    else:
        addr = v.get("address") or {}
        # Only unambiguous US city/state matches; international or incomplete addresses
        # intentionally remain unmodeled unless the venue coordinates were supplied.
        city, state = addr.get("city"), addr.get("state")
        coords = geocode(city, state) if city and state and len(state) == 2 else None
        if not coords:
            return {**result, "status": "location_unavailable"}
        lat, lon, precision = *coords, "city"
    return {**result, "status": "outdoor", "roof": roof or "reported_outdoor", "latitude": lat,
            "longitude": lon, "precision": precision}


def weather_values(v, start, get_forecast):
    if v.get("status") != "outdoor":
        return v
    # Use forecast-time weather, never subsequently observed values.
    raw = get_forecast(v["latitude"], v["longitude"], start)
    required = ("temperature_2m", "wind_speed_10m", "precipitation", "snowfall")
    if not raw or not all(finite(raw.get(k)) for k in required):
        return {**v, "status": "forecast_unavailable"}
    if not 0 <= raw["wind_speed_10m"] <= 120 or not -80 <= raw["temperature_2m"] <= 150 or raw["precipitation"] < 0 or raw["snowfall"] < 0:
        return {**v, "status": "forecast_unavailable"}
    return {**v, "status": "outdoor", **{k: raw.get(k) for k in (*required, "wind_gusts_10m", "wind_direction_10m", "precipitation_probability", "precipitation_4h", "time_utc")}}


def weather_effect(w):
    if w.get("status") == "indoor":
        return {"total": 0.0, "wind": 0.0}
    if w.get("status") != "outdoor" or not finite(w.get("wind_speed_10m")):
        return None
    wind = w["wind_speed_10m"] * (.5 if w.get("roof") == "canopy" else 1)
    wind_delta = -.15 * max(0, wind-10) - .15 * max(0, wind-15) - .20 * max(0, wind-20)
    temp = -.025 * max(0, 45-w["temperature_2m"]) - .025 * max(0, w["temperature_2m"]-90)
    precip = 0 if w.get("roof") == "canopy" else (-1.5 if w["snowfall"] > .05 else -.5 * min(3, w["precipitation"]*10))
    # Do not count a forecast rain probability as observed rain.
    return {"total": clip(wind_delta + temp + precip, -7, 0), "wind": wind_delta}


def matchup_effect(x):
    if not x:
        return None
    h, a = x.get("home") or {}, x.get("away") or {}
    keys = ("pass_share", "off_pass", "off_rush", "def_pass", "def_rush", "pass_n", "rush_n")
    if any(not all(finite(t.get(k)) for k in keys) or not .2 <= t["pass_share"] <= .85 or min(t["pass_n"], t["rush_n"]) < 100 for t in (h, a)):
        return None
    if not all(finite(x.get(k)) for k in ("home_games", "away_games", "home_plays", "away_plays")) or min(x["home_games"], x["away_games"]) < 4:
        return None
    def side(o, d, plays):
        # The base uses a 67/33 mixture. Only the deviation from that mixture
        # is added, rather than counting a team's existing efficiency twice.
        differential = (o["off_pass"] - o["off_rush"]) + (d["def_pass"] - d["def_rush"])
        return clip(.5 * .75 * .85 * clip(plays, 40, 85) * (o["pass_share"] - .67) * differential, -1.5, 1.5)
    hp, ap = side(h, a, x["home_plays"]), side(a, h, x["away_plays"])
    return {"margin": hp-ap, "total": hp+ap, "home": hp, "away": ap, "pass_share_home": h["pass_share"], "pass_share_away": a["pass_share"]}


def candidates(game, w):
    base = game.get("proj") or {}
    m, t = base.get("margin_home"), base.get("total")
    if not all(finite(x) for x in (m, t)):
        return {}
    inp = game.get("football_inputs") or {}
    sport = game["sport"]
    effects = {}
    wx, matchup = weather_effect(w), matchup_effect(inp) if sport == "nfl" else None
    if wx:
        if sport == "ncaaf":
            # Since Dec 28, 2026 the college total has its own small weather piece: replace it, never add a second one.
            effects["weather"] = {"total": .75 * wx["total"] - (inp["baseline_weather_delta"] if finite(inp.get("baseline_weather_delta")) else 0.)}
        elif finite(inp.get("pre_weather_total")) and finite(inp.get("baseline_weather_delta")):
            prior = inp["pre_weather_total"]
            # Replace the weather adjustment already present, not add a second one.
            effects["weather"] = {"total": clip(prior + wx["total"], 28, 68) - clip(prior + inp["baseline_weather_delta"], 28, 68)}
            if matchup:
                effects["weather"]["margin"] = clip(wx["wind"] * (matchup["pass_share_home"] - matchup["pass_share_away"]), -1.5, 1.5)
    if matchup:
        effects["matchup"] = {k: matchup[k] for k in ("margin", "total")}
    if "weather" in effects and "matchup" in effects:
        effects["combined"] = {k: effects["weather"][k] + effects["matchup"][k] for k in ("margin", "total") if k in effects["weather"]}
    # Distinct variants; preserve all existing held forecasts and college logic.
    if sport == "nfl":
        pressure = inp.get("pressure") or {}
        if all(finite(pressure.get("pressure_"+k)) for k in ("margin","total")):
            effects["pressure_matchup_v1"] = {k: pressure["pressure_"+k] for k in ("margin","total")}
            if all(finite(pressure.get("ol_"+k)) for k in ("margin","total")) and any(abs(pressure["ol_"+k]) > 1e-9 for k in ("margin","total")):
                effects["pressure_with_ol_v1"] = {k: pressure["pressure_"+k]+pressure["ol_"+k] for k in ("margin","total")}
    for variant, delta in effects.items():
        effects[variant] = {k: {"baseline": round(m if k == "margin" else t, 4), "challenger": round((m if k == "margin" else t)+v, 4), "delta": round(v, 4)} for k,v in delta.items()}
    return effects


def pregame(g, now):
    start, stamp = iso(g.get("start_utc")), iso(g.get("snapshot_captured_at"))
    return g.get("sport") in SPORTS and start and stamp and stamp <= now < start and not g.get("result") and not g.get("carried_snapshot") and str(g.get("status") or "").upper() in ("", "STATUS_SCHEDULED", "STATUS_PRE_GAME", "STATUS_PREGAME")


def ident(g):
    return g.get("sport"), str(g.get("event_id")), (g.get("away") or {}).get("abbr"), (g.get("home") or {}).get("abbr")


def update(dash, ledger, now, weather_by_key):
    if ledger.get("version", 1) != 1 or not isinstance(ledger.get("records", {}), dict):
        raise ValueError("unsupported football research ledger")
    rec = ledger.setdefault("records", {})
    ledger["version"] = 1
    for g in dash.get("slate") or []:
        if not pregame(g, now):
            continue
        sport, event, away, home = ident(g)
        if not away or not home or event == "None":
            continue
        k = sport + ":" + event
        w = weather_by_key.get(k) or {"status": "venue_unavailable"}
        trials = candidates(g, w)
        g["football_challenger"] = {"version": VERSION, "weather": w, "variants": trials, "research_only": True,
                                     "captured_at": now.isoformat()}
        market = {q.get("market"): (q.get("consensus") or {}).get("line") for q in g.get("markets") or []}
        for name, metrics in trials.items():
            for metric, v in metrics.items():
                line = market.get("spread" if metric == "margin" else "total")
                if not finite(line):
                    continue
                rk = "|".join((k, VERSION, name, metric))
                rec.setdefault(rk, {"sport": sport, "event": event, "away": away, "home": home, "start": g["start_utc"],
                     "model_version": g.get("model_version"), "variant": name, "metric": metric, **v, "market": -line if metric == "margin" else line,
                     "captured_at": now.isoformat(), "baseline_captured_at": g["snapshot_captured_at"], "weather_status": w.get("status")})
    finals = {}
    for g in (dash.get("slate") or []) + (dash.get("recent") or []):
        if g.get("sport") not in SPORTS or not g.get("result"):
            continue
        status = str(g.get("status") or "").upper()
        if status and "FINAL" not in status:
            continue
        h,a = g["result"].get("home_score"), g["result"].get("away_score")
        if all(finite(v) and v >= 0 for v in (h,a)):
            finals[ident(g)] = (h,a)
    stats = {}
    for r in rec.values():
        result = finals.get((r["sport"],r["event"],r["away"],r["home"]))
        if result and iso(r["start"]) and now >= iso(r["start"]):
            h,a = result
            r["actual"] = h-a if r["metric"] == "margin" else h+a
        z = stats.setdefault(r["sport"],{}).setdefault(r["variant"],{}).setdefault(r["metric"],{"graded":0,"pending":0,"active":0,"baseline":0.,"challenger":0.,"market":0.})
        if "actual" not in r:
            z["pending"]+=1
            continue
        z["graded"]+=1
        z["active"]+=int(abs(r["delta"]) >= .05)
        for x in ("baseline","challenger","market"):
            z[x]+=abs(r[x]-r["actual"])
    for variants in stats.values():
        for metrics in variants.values():
            for z in metrics.values():
                for x in ("baseline","challenger","market"):
                    z[x]=round(z[x]/z["graded"],4) if z["graded"] else None
    dash["football_challenger_results"] = {"version": VERSION, "updated_at": now.isoformat(), "sports": stats,
                                            "method": "First available pregame matched baseline, challenger and market; no automatic promotion."}
    return dash, ledger


def fetch_weather(dash, now):
    import config
    from data import espn, http, weather
    known = [x for group in config.STADIUMS.values() for x in group.values()]
    games = [g for g in dash.get("slate") or [] if pregame(g, now)]
    # Fetch event venue once per sport/day. This also supplies the location for
    # neutral-site cards and old college cards without a saved venue.
    days = {(g["sport"],iso(g["start_utc"]).astimezone(ZoneInfo("America/New_York")).date()) for g in games}
    venues = {}
    for sport, day in days:
        path = "football/nfl" if sport == "nfl" else "football/college-football"
        try:
            payload = http.get(f"{espn.SITE}/{path}/scoreboard", params={"dates": day.strftime("%Y%m%d"), "groups": 80, "limit": 500}, timeout=4, cache_seconds=300)
            for e in payload.get("events") or []:
                if e.get("competitions"):
                    venues[sport+":"+str(e["id"])] = extract_venue(e["competitions"][0])
        except Exception as e:
            print(f"Football venue feed {sport}: {type(e).__name__}")
    def geo(city,state):
        try:
            data = http.get("https://geocoding-api.open-meteo.com/v1/search", params={"name":city,"countryCode":"US","count":20}, timeout=4, cache_seconds=30*86400)
            rs = [r for r in data.get("results",[]) if norm(r.get("name"))==norm(city) and r.get("country_code")=="US" and state.upper() in US_STATES and norm(r.get("admin1"))==norm(US_STATES[state.upper()]) and finite(r.get("latitude")) and finite(r.get("longitude"))]
            return (rs[0]["latitude"],rs[0]["longitude"]) if len(rs)==1 else None
        except Exception:
            return None
    def forecast(lat,lon,start):
        try:
            raw = weather.at_time(weather.forecast(lat,lon),start)
            ft = iso((str(raw.get("time_utc"))+"+00:00") if raw and raw.get("time_utc") else None)
            return raw if ft and abs((ft-start).total_seconds()) <= 3600 else None
        except Exception:
            return None
    def one(g):
        k = g["sport"]+":"+str(g["event_id"])
        v = venues.get(k) or g.get("football_venue")
        try:
            return k, weather_values(resolve_venue(v,known,geo),iso(g["start_utc"]),forecast)
        except Exception:
            return k, {"status":"forecast_unavailable"}
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(one,games))


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, allow_nan=False, separators=(",",":"))+"\n")
    tmp.replace(path)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    a=p.parse_args()
    d=json.loads(a.dashboard.read_text())
    l=json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    now=datetime.now(timezone.utc)
    wx=fetch_weather(d,now)
    # A request may straddle kickoff: recheck eligibility at the actual capture time.
    d,l=update(d,l,datetime.now(timezone.utc),wx)
    write(a.ledger,l)
    write(a.dashboard,d)
    print("Football challenger:",len(l["records"]),"frozen paired forecasts")


if __name__=="__main__":
    main()
